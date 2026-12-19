"""Outgoing webhooks: signing against an independent Standard
Webhooks implementation, the retry schedule, dedupe, the outbox's one query,
SSRF refusals (private address, DNS rebinding through the pinned resolve),
an attempt's outcomes, the cap and the production setting.

No network: every POST is either refused before a connect or reaches a
patched socket layer / a patched sender.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import uuid
from datetime import datetime, timedelta, timezone

import httpcore
import httpx
import pytest
from sqlalchemy import event as sa_event

from app.config import Settings, settings
from app.models.webhook import WebhookDelivery, WebhookEndpoint, WebhookEvent
from app.services.webhooks import deliver, endpoints, events, signing
from app.utils import url_safety
from app.utils.url_safety.post import PostResult, post_json_sync
from tests.factories import make_user


# --------------------------------------------------------------------------- #
# Signing — checked by a reference implementation written from the spec
# --------------------------------------------------------------------------- #
def _reference_verify(secret: str, headers: dict, body: bytes) -> bool:
    """standardwebhooks.Webhook.verify, minus the clock: the spec's own steps."""
    key = base64.b64decode(secret.split("_", 1)[1])
    signed = f"{headers['webhook-id']}.{headers['webhook-timestamp']}.".encode() + body
    expected = base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode()
    for part in headers["webhook-signature"].split(" "):
        version, _, sig = part.partition(",")
        if version == "v1" and hmac.compare_digest(sig, expected):
            return True
    return False


def test_the_spec_vector_signs_byte_for_byte():
    """The Standard Webhooks reference vector (its libraries' own test)."""
    secret = "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw"
    sig = signing.sign(secret, "msg_p5jXN8AQM9LWM0D4loKWxJek", 1614265330, b'{"test": 2432232314}')
    assert sig == "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE="


def test_a_new_secret_signs_what_the_reference_verifies_and_nothing_else():
    secret = signing.new_secret()
    assert secret.startswith("whsec_") and len(base64.b64decode(secret[6:])) == signing.SECRET_BYTES
    body = json.dumps({"type": "webhook.test", "data": {"x": "ü"}}, ensure_ascii=False).encode()
    headers = signing.headers(secret, str(uuid.uuid4()), 1700000000, body)
    assert _reference_verify(secret, headers, body)
    assert not _reference_verify(secret, headers, body + b" ")
    assert not _reference_verify(signing.new_secret(), headers, body)
    assert signing.verify(secret, headers["webhook-id"], 1700000000, body, headers["webhook-signature"])


# --------------------------------------------------------------------------- #
# Retry schedule
# --------------------------------------------------------------------------- #
def test_retries_run_from_the_event_and_end_at_24_hours():
    created = datetime(2026, 11, 14, 12, 0, tzinfo=timezone.utc)
    offsets = [
        (deliver.next_attempt_at(created, made, created) - created).total_seconds()
        for made in range(1, deliver.MAX_ATTEMPTS)
    ]
    assert offsets == [60, 300, 1800, 7200, 21600, 43200, 86400]
    assert deliver.next_attempt_at(created, deliver.MAX_ATTEMPTS, created) is None
    # A late attempt (a worker outage) is due now, never in the past.
    late = created + timedelta(hours=3)
    assert deliver.next_attempt_at(created, 2, late) == late


def test_production_never_allows_private_targets():
    assert Settings.model_fields["webhooks_allow_private_targets"].default is False


# --------------------------------------------------------------------------- #
# SSRF — refused before any connect
# --------------------------------------------------------------------------- #
@pytest.fixture()
def no_private(monkeypatch):
    monkeypatch.setattr(settings, "webhooks_allow_private_targets", False)


@pytest.fixture()
def connects(monkeypatch):
    """Every TCP connect the real transport would make, refused and recorded."""
    seen: list[str] = []

    def fake_connect(self, host, port, timeout=None, local_address=None, socket_options=None):
        seen.append(host)
        raise httpcore.ConnectError("blocked in tests")

    monkeypatch.setattr(httpcore.SyncBackend, "connect_tcp", fake_connect)
    return seen


@pytest.mark.parametrize("url", [
    "http://example.com/hook",            # not https
    "https://user:pw@example.com/hook",   # userinfo
    "https://localhost/hook",             # blocked name
])
def test_a_bad_target_is_refused_without_a_connect(url, connects, monkeypatch):
    monkeypatch.setattr(url_safety, "_resolve", lambda host: ["93.184.216.34"])
    with pytest.raises(url_safety.UnsafeUrlError):
        post_json_sync(url, b"{}", headers={})
    assert connects == []


@pytest.mark.parametrize("address", ["169.254.169.254", "10.0.0.5", "127.0.0.1", "192.168.1.2"])
def test_a_name_resolving_private_is_refused_at_the_attempt(address, connects, monkeypatch):
    monkeypatch.setattr(url_safety, "_resolve", lambda host: [address])
    with pytest.raises(url_safety.UnsafeUrlError) as raised:
        post_json_sync("https://hooks.example.com/in", b"{}", headers={})
    assert raised.value.private is True and connects == []


def test_dns_rebinding_cannot_move_the_connect_to_a_private_address(connects, mock_http, monkeypatch):
    """Public for the check, metadata IP for any later lookup: the connect goes
    to the pinned public address, and the name is resolved once per attempt.
    (respx lets this one host through to the real transport, whose socket layer
    ``connects`` replaces.)"""
    mock_http.route(host="rebind.example.com").pass_through()
    answers = iter([["93.184.216.34"], ["169.254.169.254"], ["169.254.169.254"]])
    lookups: list[str] = []

    def rebinding(host):
        lookups.append(host)
        return next(answers)

    monkeypatch.setattr(url_safety, "_resolve", rebinding)
    with pytest.raises(Exception) as raised:
        post_json_sync("https://rebind.example.com/in", b"{}", headers={})
    assert isinstance(raised.value, httpx.ConnectError), repr(raised.value)
    assert connects == ["93.184.216.34"]
    assert lookups == ["rebind.example.com"]


# --------------------------------------------------------------------------- #
# Endpoints, the outbox and an attempt (DB)
# --------------------------------------------------------------------------- #
def _endpoint(db, user, *, events_=("post.published",), **kw) -> WebhookEndpoint:
    ep = WebhookEndpoint(
        id=uuid.uuid4(), user_id=user.id, name="hook", url="https://hooks.example.com/in",
        secret=signing.new_secret(), events=list(events_), **kw,
    )
    db.add(ep)
    db.flush()
    return ep


@pytest.fixture()
def no_enqueue(monkeypatch):
    sent: list[str] = []
    monkeypatch.setattr("app.tasks.webhooks.deliver_webhook.delay", lambda delivery_id: sent.append(delivery_id))
    return sent


@pytest.mark.db
def test_create_refuses_a_private_url_and_http(db, no_private, monkeypatch):
    user = make_user(db)
    monkeypatch.setattr(url_safety, "_resolve", lambda host: ["169.254.169.254"])
    with pytest.raises(endpoints.WebhookError) as raised:
        endpoints.create_endpoint(db, user.id, url="https://metadata.example/", events_=["post.published"])
    assert raised.value.code == "private_address"
    with pytest.raises(endpoints.WebhookError) as raised:
        endpoints.create_endpoint(db, user.id, url="http://169.254.169.254/", events_=["post.published"])
    assert raised.value.code == "invalid_argument"
    assert db.query(WebhookEndpoint).filter_by(user_id=user.id).count() == 0


@pytest.mark.db
def test_a_new_url_for_a_webhook_that_is_no_one_s_looks_nothing_up(db, monkeypatch):
    """A lookup of a host that never answers, asked for a webhook the caller does not have, must not happen:
    each one held a database connection for as long as the caller's name server liked."""
    user, other = make_user(db), make_user(db)
    theirs = _endpoint(db, other)
    looked = []
    monkeypatch.setattr(endpoints, "_url", lambda url: looked.append(url) or url)
    for webhook_id in (uuid.uuid4(), theirs.id):
        with pytest.raises(endpoints.WebhookError) as refused:
            endpoints.update_endpoint(db, user.id, webhook_id, url="https://stall.example/")
        assert refused.value.code == "not_found"
    assert looked == []
    mine = _endpoint(db, user)
    assert endpoints.update_endpoint(db, user.id, mine.id, url="https://ok.example/hook")["url"] == "https://ok.example/hook"
    assert looked == ["https://ok.example/hook"]


@pytest.mark.db
def test_ten_webhooks_is_the_cap(db, no_private, monkeypatch):
    user = make_user(db)
    monkeypatch.setattr(url_safety, "_resolve", lambda host: ["93.184.216.34"])
    for i in range(endpoints.MAX_ENDPOINTS):
        row, secret = endpoints.create_endpoint(
            db, user.id, url=f"https://hooks.example.com/{i}", events_=["post.published"],
        )
        assert secret.startswith("whsec_") and secret not in json.dumps(row)
    with pytest.raises(endpoints.WebhookError) as raised:
        endpoints.create_endpoint(db, user.id, url="https://hooks.example.com/x", events_=["post.published"])
    assert (raised.value.code, raised.value.fields["limit"]) == ("conflict", 10)


@pytest.mark.db
def test_a_user_with_no_endpoint_costs_one_exists_query(db, no_enqueue):
    user = make_user(db)
    statements: list[str] = []
    listener = lambda *a: statements.append(a[2])  # noqa: E731
    sa_event.listen(db.get_bind(), "before_cursor_execute", listener)
    try:
        ids = events.emit(db, user_id=user.id, type="post.published", data={"x": 1}, dedupe_key="k:1")
    finally:
        sa_event.remove(db.get_bind(), "before_cursor_execute", listener)
    assert ids == [] and len(statements) == 1 and "EXISTS" in statements[0].upper()


@pytest.mark.db
def test_one_outcome_reported_twice_is_one_event_and_one_delivery(db, no_enqueue):
    user = make_user(db)
    ep = _endpoint(db, user, events_=("post.published", "post.failed"))
    _endpoint(db, user, events_=("post.scheduled",))  # not subscribed: no delivery
    first = events.emit(db, user_id=user.id, type="post.published", data={"a": 1}, dedupe_key="post.published:sp:1")
    again = events.emit(db, user_id=user.id, type="post.published", data={"a": 1}, dedupe_key="post.published:sp:1")
    db.commit()
    assert len(first) == 1 and again == []
    assert db.query(WebhookEvent).filter_by(user_id=user.id).count() == 1
    (delivery,) = db.query(WebhookDelivery).all()
    assert delivery.endpoint_id == ep.id and delivery.status == "pending"
    assert no_enqueue == [str(first[0])]  # enqueued after the commit, once
    body = db.get(WebhookEvent, delivery.event_id).payload
    assert set(body) == {"id", "type", "timestamp", "data"} and body["type"] == "post.published"


@pytest.mark.db
def test_an_account_filter_and_a_disabled_endpoint_get_nothing(db, no_enqueue):
    user = make_user(db)
    other = str(uuid.uuid4())
    _endpoint(db, user, connection_ids=[other])
    _endpoint(db, user, is_enabled=False, disabled_reason="user")
    assert events.emit(
        db, user_id=user.id, type="post.published", data={}, dedupe_key="k:2", connection_id=uuid.uuid4(),
    ) == []


def _due(db, user, **ep_kw):
    ep = _endpoint(db, user, **ep_kw)
    (delivery_id,) = events.emit(db, user_id=user.id, type="post.published", data={"n": 1}, dedupe_key=f"k:{uuid.uuid4()}")
    db.commit()
    return ep, delivery_id


@pytest.mark.db
def test_a_500_is_retried_at_the_next_offset_and_a_2xx_succeeds(db, no_enqueue, monkeypatch):
    user = make_user(db)
    ep, delivery_id = _due(db, user)
    sent: list[dict] = []

    def fake_post(url, body, *, headers, **kw):
        sent.append({"url": url, "headers": headers, "body": body})
        return PostResult(status_code=500 if len(sent) == 1 else 204, elapsed_ms=3)

    monkeypatch.setattr(deliver, "post_json_sync", fake_post)
    outcome = deliver.attempt(db, delivery_id)
    row = db.get(WebhookDelivery, delivery_id)
    db.refresh(row)
    assert (outcome.status, row.status, row.attempt, row.last_status_code) == ("pending", "pending", 1, 500)
    assert abs((row.next_attempt_at - row.created_at).total_seconds() - 60) < 2
    assert _reference_verify(ep.secret, sent[0]["headers"], sent[0]["body"])

    # Not due yet: a second enqueue sends nothing.
    assert deliver.attempt(db, delivery_id).status == "skipped" and len(sent) == 1
    row.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    assert deliver.attempt(db, delivery_id).status == "succeeded"
    db.refresh(row)
    db.refresh(ep)
    assert (row.status, row.attempt, row.next_attempt_at) == ("succeeded", 2, None)
    assert ep.consecutive_failures == 0 and ep.last_success_at is not None
    # Same event id on the retry: the receiver can drop a repeat.
    assert sent[0]["headers"]["webhook-id"] == sent[1]["headers"]["webhook-id"]


@pytest.mark.db
def test_a_410_turns_the_endpoint_off(db, no_enqueue, monkeypatch):
    user = make_user(db)
    ep, delivery_id = _due(db, user)
    monkeypatch.setattr(deliver, "post_json_sync", lambda *a, **k: PostResult(410, 1))
    deliver.attempt(db, delivery_id)
    db.refresh(ep)
    assert (ep.is_enabled, ep.disabled_reason) == (False, "gone")
    assert db.get(WebhookDelivery, delivery_id).status == "failed"


@pytest.mark.db
def test_an_attempt_resolving_private_is_recorded_not_sent(db, no_enqueue, no_private, connects, monkeypatch):
    user = make_user(db)
    _, delivery_id = _due(db, user)
    monkeypatch.setattr(url_safety, "_resolve", lambda host: ["10.1.2.3"])
    outcome = deliver.attempt(db, delivery_id)
    assert (outcome.status, outcome.error) == ("pending", "private_address") and connects == []


@pytest.mark.db
def test_the_last_retry_fails_the_delivery(db, no_enqueue, monkeypatch):
    user = make_user(db)
    _, delivery_id = _due(db, user)
    row = db.get(WebhookDelivery, delivery_id)
    row.attempt = deliver.MAX_ATTEMPTS - 1
    db.commit()
    monkeypatch.setattr(deliver, "post_json_sync", lambda *a, **k: PostResult(503, 1))
    assert deliver.attempt(db, delivery_id).status == "failed"
    db.refresh(row)
    assert (row.attempt, row.next_attempt_at) == (deliver.MAX_ATTEMPTS, None)


# --------------------------------------------------------------------------- #
# More webhooks than the plan has (a move from Studio to Starter): the oldest work
# --------------------------------------------------------------------------- #
def _past_a_starter_plan(db, **second):
    user = make_user(db, plan="starter")
    day = datetime.now(timezone.utc) - timedelta(days=9)
    first = _endpoint(db, user, created_at=day)
    return user, first, _endpoint(db, user, created_at=day + timedelta(days=1), **second)


def _emit(db, user) -> list:
    ids = events.emit(db, user_id=user.id, type="post.published", data={}, dedupe_key=f"k:{uuid.uuid4()}")
    return [db.get(WebhookDelivery, i).endpoint_id for i in ids]


@pytest.mark.db
def test_it_works_again_on_a_bigger_plan_or_when_another_is_off(db, no_enqueue):
    user, first, second = _past_a_starter_plan(db)
    user.plan = "growth"
    db.flush()
    assert set(_emit(db, user)) == {first.id, second.id}
    user.plan = "starter"
    db.flush()
    assert endpoints.update_endpoint(db, user.id, first.id, is_enabled=False)["disabled_reason"] == "user"
    assert _emit(db, user) == [second.id]


@pytest.mark.db
def test_an_account_from_before_the_plans_keeps_every_webhook(db, no_enqueue):
    user = make_user(db)
    assert set(_emit(db, user)) == set()
    made = {_endpoint(db, user).id for _ in range(4)}
    assert set(_emit(db, user)) == made
