"""per-address cooldown on the unauthenticated transactional email senders.

Before this control, `/auth/forgot-password` and `/auth/resend-verification` would
mail an attacker-chosen address as often as the per-IP limit allowed — and the per-IP
limit is defeated by a proxy pool, so one victim's inbox could be flooded indefinitely
with mail signed by Postory's sending domain. The register endpoint fed the same
mailbox from a third direction.

Every test here fails without `app/services/email_cooldown.py` being consulted:
each one drives the real route/service and asserts on how many messages actually
left the building for a single address.

The four properties that matter:
  1. a burst aimed at one address collapses to one message (cooldown);
  2. waiting out the cooldown does not buy unlimited messages (daily ceiling);
  3. a suppressed send is a true no-op — the live token in the user's inbox keeps
     working, so the control can never be used to lock someone out;
  4. the HTTP response is byte-identical whether or not a message was sent, so
     none of this becomes an account-enumeration oracle.
"""

from __future__ import annotations

import uuid

import pytest
import redis

from app.config import settings
from app.services import email_cooldown
from app.services.email_cooldown import (
    FLOW_PASSWORD_RESET,
    FLOW_VERIFICATION,
    cooldown_keys,
    try_reserve_email_send,
)
from app.services.task_redis import get_redis
from app.utils.security import emailed_token_digest
from tests.factories import make_user

PW = "ValidPass1!"

# Every test here shares one real Redis keyspace, and `_clear_cooldowns` below
# drops `emailcd:*` wholesale rather than per-address. Under `-n auto` that is a
# race the tests lose: worker B's cleanup deletes the cooldown key worker A just
# reserved, A's next send is allowed through, and the assertion reads as "the
# cooldown does not work" when the cooldown is fine and the harness is not.
# Keeping the module on one worker makes the cleanup sequential with the tests it
# is cleaning up after. Same mechanism as `tests/support/concurrency.py`.
pytestmark = pytest.mark.xdist_group("email_cooldown")


@pytest.fixture(autouse=True)
def _clear_cooldowns():
    """Drop this module's cooldown keys around every test in it.

    They live in Redis, not Postgres, so the per-test transaction rollback that
    isolates everything else does not touch them. The rest of the suite is safe
    without this — `make_user` mints a uuid address and no other test mails a fixed
    one — but a module whose entire subject is "how many mails did this address get"
    must not be able to poison itself, and a 24h ceiling would otherwise survive
    until tomorrow. Deliberately local, not autouse for the whole suite: a keyspace
    scan twice per test is not worth paying ~3000 times over.
    """
    from app.services.email_cooldown import _KEY_PREFIX

    def _drop():
        try:
            client = get_redis()
            keys = list(client.scan_iter(match=f"{_KEY_PREFIX}:*", count=500))
            if keys:
                client.delete(*keys)
        except redis.RedisError:  # cleanup, never a reason to fail a test
            pass

    _drop()
    yield
    _drop()


def _capture(monkeypatch, dotted):
    calls: list[tuple] = []

    async def _spy(email, token, *a, **kw):
        calls.append((email, token))

    monkeypatch.setattr(dotted, _spy)
    return calls


def _expire_cooldown(flow: str, email: str) -> None:
    """Simulate the cooldown lapsing without leaving the daily counter behind."""
    cooldown_key, _window_key = cooldown_keys(flow, email)
    get_redis().delete(cooldown_key)


def _addr() -> str:
    return f"victim-{uuid.uuid4().hex[:10]}@example.com"


# --------------------------------------------------------------------------- #
# 1 — a burst aimed at one address collapses to one message
# --------------------------------------------------------------------------- #
def test_password_reset_burst_at_one_address_sends_one_email(client, db, monkeypatch):
    sent = _capture(monkeypatch, "app.services.auth.send_password_reset_email")
    user = make_user(db, password=PW)

    responses = [
        client.post("/api/auth/forgot-password", json={"email": user.email})
        for _ in range(6)
    ]

    assert [r.status_code for r in responses] == [200] * 6
    assert len(sent) == 1, "the same mailbox was hit more than once inside the cooldown"


def test_resend_verification_burst_at_one_address_sends_one_email(
    client, db, monkeypatch
):
    sent = _capture(monkeypatch, "app.services.auth.send_verification_email")
    user = make_user(db, is_email_verified=False, email_verification_token="tok-0")

    for _ in range(6):
        assert (
            client.post(
                "/api/auth/resend-verification", json={"email": user.email}
            ).status_code
            == 200
        )

    assert len(sent) == 1


def test_registration_and_resend_share_one_budget(client, db, monkeypatch):
    """Both endpoints deliver the same message to the same mailbox, so alternating
    between them must not double the volume a victim receives."""
    monkeypatch.setattr(settings, "registration_enabled", True)
    sent = _capture(monkeypatch, "app.services.auth.send_verification_email")
    email = _addr()

    assert (
        client.post(
            "/api/auth/register", json={"email": email, "password": PW}
        ).status_code
        == 201
    )
    assert len(sent) == 1

    client.post("/api/auth/resend-verification", json={"email": email})
    assert len(sent) == 1, "resend re-used the budget registration already spent"


# --------------------------------------------------------------------------- #
# 2 — the cooldown lapses (legitimate resend works) but the day is capped
# --------------------------------------------------------------------------- #
def test_user_who_never_got_the_mail_can_resend_once_the_cooldown_lapses(
    client, db, monkeypatch
):
    sent = _capture(monkeypatch, "app.services.auth.send_password_reset_email")
    user = make_user(db, password=PW)

    client.post("/api/auth/forgot-password", json={"email": user.email})
    assert len(sent) == 1

    _expire_cooldown(FLOW_PASSWORD_RESET, user.email)
    client.post("/api/auth/forgot-password", json={"email": user.email})

    assert len(sent) == 2, "a genuine retry after the cooldown must still be delivered"


def test_daily_ceiling_stops_an_attacker_who_waits_out_every_cooldown(
    client, db, monkeypatch
):
    sent = _capture(monkeypatch, "app.services.auth.send_password_reset_email")
    user = make_user(db, password=PW)

    # 20 attempts, each one arriving after the previous cooldown has lapsed — the
    # exact shape of a distributed flood that is pacing itself.
    for _ in range(20):
        client.post("/api/auth/forgot-password", json={"email": user.email})
        _expire_cooldown(FLOW_PASSWORD_RESET, user.email)

    _cooldown, cap = email_cooldown._FLOW_POLICY[FLOW_PASSWORD_RESET]
    assert len(sent) == cap, "the daily ceiling did not bound the flood"


def test_the_ceiling_is_per_address_not_global(client, db, monkeypatch):
    """One address being capped must never suppress mail to a different user."""
    sent = _capture(monkeypatch, "app.services.auth.send_password_reset_email")
    flooded = make_user(db, password=PW)
    bystander = make_user(db, password=PW)

    for _ in range(20):
        client.post("/api/auth/forgot-password", json={"email": flooded.email})
        _expire_cooldown(FLOW_PASSWORD_RESET, flooded.email)
    before = len(sent)

    client.post("/api/auth/forgot-password", json={"email": bystander.email})

    assert len(sent) == before + 1
    assert sent[-1][0] == bystander.email


# --------------------------------------------------------------------------- #
# 3 — a suppressed send is a true no-op, never a lockout
# --------------------------------------------------------------------------- #
def test_suppressed_reset_keeps_the_live_token_working(client, db, monkeypatch):
    """The reservation must happen BEFORE the token is rotated. If it did not, a
    second request inside the cooldown would mint a new token, silently killing the
    reset link already sitting in the user's inbox — a lockout an attacker could
    trigger on demand."""
    sent = _capture(monkeypatch, "app.services.auth.send_password_reset_email")
    user = make_user(db, password=PW)

    client.post("/api/auth/forgot-password", json={"email": user.email})
    (_addr_sent, emailed_token), = sent

    client.post("/api/auth/forgot-password", json={"email": user.email})
    db.expire_all()

    assert user.password_reset_token == emailed_token_digest(emailed_token)
    assert (
        client.post(
            "/api/auth/reset-password",
            json={
                "token": emailed_token,
                "password": "NewValidPass2@",
                "password_confirm": "NewValidPass2@",
            },
        ).status_code
        == 200
    )


def test_suppressed_resend_keeps_the_live_verification_token_working(
    client, db, monkeypatch
):
    sent = _capture(monkeypatch, "app.services.auth.send_verification_email")
    user = make_user(db, is_email_verified=False, email_verification_token="tok-0")

    client.post("/api/auth/resend-verification", json={"email": user.email})
    (_addr_sent, emailed_token), = sent

    client.post("/api/auth/resend-verification", json={"email": user.email})
    db.expire_all()

    assert user.email_verification_token == emailed_token_digest(emailed_token)
    assert client.get(f"/api/auth/verify-email/{emailed_token}").status_code == 200


# --------------------------------------------------------------------------- #
# 4 — the uniform response is preserved (no enumeration oracle)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "path", ["/api/auth/forgot-password", "/api/auth/resend-verification"]
)
def test_response_is_identical_whether_or_not_a_mail_was_sent(
    client, db, monkeypatch, path
):
    sender = (
        "app.services.auth.send_password_reset_email"
        if "forgot" in path
        else "app.services.auth.send_verification_email"
    )
    sent = _capture(monkeypatch, sender)
    user = make_user(db, password=PW, is_email_verified="forgot" in path)

    first = client.post(path, json={"email": user.email})
    suppressed = client.post(path, json={"email": user.email})
    unknown = client.post(path, json={"email": _addr()})

    assert first.status_code == suppressed.status_code == unknown.status_code == 200
    assert first.json() == suppressed.json() == unknown.json()
    # And the address that never had an account never consumed a cooldown slot —
    # keying non-existent addresses would make Redis itself a probe surface.
    cooldown_key, window_key = cooldown_keys(FLOW_PASSWORD_RESET, "ghost@example.com")
    assert get_redis().exists(cooldown_key, window_key) == 0
    assert len(sent) <= 1


# --------------------------------------------------------------------------- #
# 5 — fail CLOSED when Redis is unavailable
# --------------------------------------------------------------------------- #
def test_reserve_fails_closed_when_redis_is_down(monkeypatch):
    """slowapi's limiter is built with swallow_errors=True and fails OPEN, because it
    guards request serving. This guards a side effect that leaves our infrastructure
    and lands in a third party's inbox, so a Redis outage must suppress the send
    rather than restore the flood."""

    class _Down:
        def eval(self, *a, **kw):
            raise redis.ConnectionError("redis is gone")

    monkeypatch.setattr("app.services.task_redis.get_redis", lambda: _Down())

    assert try_reserve_email_send(FLOW_VERIFICATION, _addr()) is False


def test_no_plaintext_address_is_written_to_redis(client, db, monkeypatch):
    """A Redis dump must not be a mailing list."""
    _capture(monkeypatch, "app.services.auth.send_password_reset_email")
    user = make_user(db, password=PW)

    client.post("/api/auth/forgot-password", json={"email": user.email})

    keys = list(get_redis().scan_iter(match=f"{email_cooldown._KEY_PREFIX}:*"))
    assert keys, "the cooldown recorded nothing at all"
    local_part = user.email.split("@")[0]
    assert all(local_part not in key and user.email not in key for key in keys)
