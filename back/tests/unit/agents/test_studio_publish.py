"""Publish now from a Studio chat on the real database.

``services/studio_publish`` runs the AI apps' own publish code
(``publish_ops.preflight_body`` / ``dispatch_confirmed``) with the Studio
principal against this test's savepoint. ``publish_post_task.delay`` is recorded,
never queued, so no platform is called; the per-account pace decision is stubbed
off (the account lock is still taken) as in ``tests/unit/mcp/conftest.py``. No
model is called.

What it holds: an offer mints one bound token per account and dispatches nothing;
only the click on that offer, unexpired, dispatches — every account of a several-
account post; a post edited since the preview is refused whole with nothing spent;
a token is spent once (a replayed click answers with the same deliveries); a
Studio token is never an AI app's and needs no approval page; an account posted
to minutes ago is a WARNING on the card (with "Schedule at" its next paced time)
and the click still publishes, while an AI app is still refused by the pace.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.mcp.pace_ops import require_pace as _real_require_pace
from app.models.publish_task import PublishTask
from app.services import studio_publish
from tests.factories import make_credit_purchase, make_post, make_user, make_x_connection
from tests.factories.scheduling import make_publish_task
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.factories.credits import grant_channels

pytestmark = pytest.mark.db


@pytest.fixture()
def sent(monkeypatch) -> list[str]:
    """``publish_post_task.delay`` recorded: the publish task ids handed to Celery."""
    out: list[str] = []

    def fake_delay(**kwargs):
        out.append(kwargs["publish_task_id"])
        return SimpleNamespace(id=f"celery-{len(out)}")

    monkeypatch.setattr("app.tasks.publisher.publish_post_task.delay", fake_delay)
    return out


@pytest.fixture()
def pair(db, fake_redis, monkeypatch):  # noqa: F811
    """A funded user with X accounts alpha and beta (a bought slot), pace off."""
    from app.mcp import pace_ops
    from app.services.publish import pacing

    monkeypatch.setattr(pace_ops, "require_pace", lambda _db, _target, at, **_kw: pacing.PaceVerdict(1, at))
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    grant_channels(db, user)
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    alpha = make_x_connection(db, user, platform_user_id="1", platform_username="alpha", created_at=start)
    beta = make_x_connection(db, user, platform_user_id="2", platform_username="beta",
                             created_at=start + timedelta(days=1))
    db.commit()
    return user, alpha, beta


def _post(db, user, conn, text="Tea, brewed slowly, tastes better."):
    post = make_post(db, user, content=text, social_connection_id=conn.id)
    db.commit()
    return post


def test_an_offer_mints_a_token_per_account_and_dispatches_nothing(db, pair, sent):
    from app.mcp import confirm_store

    user, alpha, beta = pair
    post = _post(db, user, alpha)

    results, made = studio_publish.offer(db, user, post, [str(alpha.id), str(beta.id)], session_post_id="p1")

    assert [r.code for r in results] == ["publish_offered"]
    assert made["target_ids"] == [str(alpha.id), str(beta.id)]
    assert made["preview"] == "Tea, brewed slowly, tastes better."
    assert made["credits"] == sum(t["credits"] for t in made["targets"])
    tokens = [t["token"] for t in made["targets"]]
    assert len(set(tokens)) == 2
    for target, token in zip(made["targets"], tokens):
        record = confirm_store.peek(token)
        assert record["connection_id"] == target["connection_id"] and record["in_app"] is True
        assert record["fingerprint"] == target["content_digest"]
    assert sent == [] and db.query(PublishTask).count() == 0
    card = studio_publish.card(made)
    assert card["kind"] == "publish_offer" and "token" not in repr(card)


def test_browser_approval_mints_no_approval_page_for_a_studio_offer(db, pair, sent):
    user, alpha, _beta = pair
    user.mcp_require_browser_approval = True
    db.commit()
    post = _post(db, user, alpha)

    _results, made = studio_publish.offer(db, user, post, [str(alpha.id)])
    out = studio_publish.confirm(db, user, made, made["offer_id"])

    assert [r.code for r in out] == ["publishing"], out
    assert len(sent) == 1


def test_the_click_publishes_to_every_account_once(db, pair, sent):
    user, alpha, beta = pair
    post = _post(db, user, alpha)
    _results, made = studio_publish.offer(db, user, post, [str(alpha.id), str(beta.id)])

    out = studio_publish.confirm(db, user, made, made["offer_id"])

    assert [r.code for r in out] == ["publishing"], out
    db.expire_all()
    rows = db.query(PublishTask).all()
    assert {str(r.social_connection_id) for r in rows} == {str(alpha.id), str(beta.id)}
    assert all(r.created_via == "chat" and r.mcp_grant_id is None for r in rows)
    assert sorted(out[0].params["publish_task_ids"]) == sorted(str(r.id) for r in rows)
    assert sorted(out[0].params["task_ids"]) == sorted(r.celery_task_id for r in rows)  # what the card polls
    assert sorted(sent) == sorted(str(r.id) for r in rows)

    # The same click replayed: the tokens are spent, the deliveries answer again.
    again = studio_publish.confirm(db, user, made, made["offer_id"])
    assert [r.code for r in again] == ["publishing"]
    assert db.query(PublishTask).count() == 2 and len(sent) == 2


def test_a_post_edited_after_the_preview_is_refused_whole(db, pair, sent):
    from app.mcp import confirm_store

    user, alpha, beta = pair
    post = _post(db, user, alpha)
    _results, made = studio_publish.offer(db, user, post, [str(alpha.id), str(beta.id)])
    post.content = "Tea, brewed in a hurry."
    db.commit()

    out = studio_publish.confirm(db, user, made, made["offer_id"])

    assert [r.code for r in out] == ["draft_changed"]
    assert sent == [] and db.query(PublishTask).count() == 0
    # Nothing spent: the tokens are still the user's (a fresh offer replaces them anyway).
    assert all(confirm_store.peek(t["token"])["state"] == "approved" for t in made["targets"])


def test_a_stale_or_expired_offer_is_refused(db, pair, sent):
    user, alpha, _beta = pair
    post = _post(db, user, alpha)
    _results, made = studio_publish.offer(db, user, post, [str(alpha.id)])

    assert [r.code for r in studio_publish.confirm(db, user, None, made["offer_id"])] == ["publish_offer_spent"]
    assert [r.code for r in studio_publish.confirm(db, user, made, "another")] == ["publish_offer_spent"]
    later = datetime.now(timezone.utc) + timedelta(minutes=11)
    assert [r.code for r in studio_publish.confirm(db, user, made, made["offer_id"], now=later)] == [
        "publish_offer_expired"]
    assert sent == []


def test_a_studio_token_is_never_an_ai_apps(db, pair, sent):
    """An MCP caller holding a Studio token (it never leaves the server) cannot spend it."""
    from app.mcp import publish_ops
    from app.mcp.errors import McpFailure

    user, alpha, _beta = pair
    post = _post(db, user, alpha)
    _results, made = studio_publish.offer(db, user, post, [str(alpha.id)])
    ai_app = SimpleNamespace(grant_id=None, created_via="mcp", in_app=False)

    with pytest.raises(McpFailure) as raised:
        publish_ops.verify_token(ai_app, user, post, alpha, token=made["targets"][0]["token"], kind="publish")

    assert raised.value.code == "confirmation_mismatch"


@pytest.fixture()
def posted_3_min_ago(db, pair, monkeypatch):
    """The real pace on, and alpha got a Postory post 3 minutes ago."""
    from app.mcp import pace_ops

    monkeypatch.setattr(pace_ops, "require_pace", _real_require_pace)
    user, alpha, _beta = pair
    earlier = make_post(db, user, content="An earlier post.", social_connection_id=alpha.id)
    at = datetime.now(timezone.utc) - timedelta(minutes=3)
    make_publish_task(db, user, post=earlier, connection=alpha, status="success", completed_at=at, created_at=at)
    db.commit()
    return at


def test_a_recent_post_is_a_warning_on_the_offer_and_the_click_publishes(db, pair, sent, posted_3_min_ago):
    user, alpha, beta = pair
    post = _post(db, user, alpha)

    results, made = studio_publish.offer(db, user, post, [str(alpha.id), str(beta.id)])

    assert [r.code for r in results] == ["publish_offered"], results
    assert made["target_ids"] == [str(alpha.id), str(beta.id)]
    [warning] = made["pace_warnings"]
    assert warning["connection_id"] == str(alpha.id) and warning["code"] == "posting_too_often"
    assert warning["minutes_ago"] == 3
    paced = datetime.fromisoformat(warning["next_allowed_at"])
    assert paced >= posted_3_min_ago + timedelta(minutes=10)
    card = studio_publish.card(made)
    assert card["pace_warnings"] == [warning] and card["next_allowed_at"] == warning["next_allowed_at"]
    # The card validates as the reply's card the chat reads.
    from app.schemas.session import ActionCard

    assert ActionCard.model_validate(card).pace_warnings[0].minutes_ago == 3

    out = studio_publish.confirm(db, user, made, made["offer_id"])

    assert [r.code for r in out] == ["publishing"], out
    db.expire_all()
    assert {str(r.social_connection_id) for r in db.query(PublishTask).filter(PublishTask.post_id == post.id)} == {
        str(alpha.id), str(beta.id)}
    assert len(sent) == 2


def test_an_ai_app_is_still_refused_by_the_pace(db, pair, sent, posted_3_min_ago):
    from app.mcp import pace_ops, publish_ops
    from app.mcp.errors import RateLimited

    user, alpha, _beta = pair
    post = _post(db, user, alpha)
    ai_app = SimpleNamespace(grant_id=None, created_via="mcp", in_app=False)

    with pytest.raises(RateLimited) as raised:
        publish_ops.preflight_body(db, ai_app, user, post, alpha)
    assert raised.value.code == "posting_too_often" and raised.value.fields["next_allowed_at"]
    with pytest.raises(RateLimited):
        pace_ops.pace_for(ai_app, db, alpha, datetime.now(timezone.utc), post=post, texts=["x"],
                          exclude_post_id=post.id)
    assert sent == []


def test_accounts_with_their_own_versions_each_show_theirs_on_the_card(db, pair, sent):
    """Alpha posts the shared text, beta its own version — the confirmation
    shows both, each under its account, not alpha's text for both."""
    user, alpha, beta = pair
    post = _post(db, user, alpha, text="Tea, brewed slowly.")
    post.per_connection_settings = {str(beta.id): {"target": True, "parts_override": ["Beta's own tea take."]}}
    db.commit()

    _results, made = studio_publish.offer(db, user, post, [str(alpha.id), str(beta.id)])

    assert made["preview"] == "X @alpha:\nTea, brewed slowly.\n\nX @beta:\nBeta's own tea take."
    assert studio_publish.card(made)["preview"] == made["preview"]
    # Each version is its own block on the card: its accounts and its full parts.
    card = studio_publish.card(made)
    assert [(p["label"], p["connection_ids"], [part["text"] for part in p["parts"]]) for p in card["previews"]] == [
        ("X @alpha", [str(alpha.id)], ["Tea, brewed slowly."]),
        ("X @beta", [str(beta.id)], ["Beta's own tea take."]),
    ]
    from app.schemas.session import ActionCard

    assert ActionCard(**card).previews[1].parts[0].text == "Beta's own tea take."


def test_one_version_for_every_account_keeps_the_single_preview(db, pair, sent):
    user, alpha, beta = pair
    post = _post(db, user, alpha, text="Tea, brewed slowly.")
    post.per_connection_settings = {str(beta.id): {"target": True}}
    db.commit()

    _results, made = studio_publish.offer(db, user, post, [str(alpha.id), str(beta.id)])

    assert made["preview"] == "Tea, brewed slowly."
    assert studio_publish.card(made)["previews"] == []


def test_a_versions_media_rides_on_its_block():
    body = {"preview": {"parts": [
        {"text": "One", "attachments": [{"id": "m1", "url": "https://cdn/m1.jpg", "mime_type": "image/jpeg"}]},
        {"text": "Follow me", "kind": "finisher", "attachments": []},
    ]}}
    assert studio_publish._version_parts(body) == [
        {"text": "One", "kind": None, "media": [{"id": "m1", "url": "https://cdn/m1.jpg", "mime_type": "image/jpeg"}]},
        {"text": "Follow me", "kind": "finisher", "media": []},
    ]


# ---: a post already queued on the account ------------------------------------------

@pytest.fixture()
def fired(monkeypatch) -> list[str]:
    """``publish_scheduled_post.delay`` recorded: the queued deliveries the Calendar's Publish now sent."""
    out: list[str] = []
    monkeypatch.setattr("app.tasks.publisher.publish_scheduled_post.delay",
                        lambda sp_id: out.append(sp_id) or SimpleNamespace(id=f"celery-sp-{len(out)}"))
    return out


def _queued(db, user, conn, status="pending"):
    from tests.factories import make_scheduled_post

    post = make_post(db, user, content="Tea, brewed slowly, tastes better.", status="scheduled",
                     social_connection_id=conn.id)
    row = make_scheduled_post(db, user, post, conn, status=status)
    db.commit()
    return post, row


def test_a_reminded_post_is_queued_too_and_one_mixed_with_an_unqueued_account_publishes_both(
        db, pair, sent, fired):
    from app.models.scheduled_post import ScheduledPost

    user, alpha, beta = pair
    post, row = _queued(db, user, alpha, status="reminded")

    _results, made = studio_publish.offer(db, user, post, [str(alpha.id), str(beta.id)])

    assert made["target_ids"] == [str(alpha.id), str(beta.id)]
    by = {t["connection_id"]: t for t in made["targets"]}
    assert by[str(alpha.id)]["scheduled_post_id"] == str(row.id) and by[str(beta.id)]["token"]

    out = studio_publish.confirm(db, user, made, made["offer_id"])

    assert [r.code for r in out] == ["publishing"], out
    assert sorted(out[0].connection_ids) == sorted([str(alpha.id), str(beta.id)])
    db.expire_all()
    assert db.get(ScheduledPost, row.id).status == "publishing" and fired == [str(row.id)]
    [task] = db.query(PublishTask).all()
    assert str(task.social_connection_id) == str(beta.id) and sent == [str(task.id)]


def test_a_post_already_going_out_says_so_never_a_conflict(db, pair, sent, fired):
    user, alpha, _beta = pair
    post, _row = _queued(db, user, alpha, status="publishing")

    results, made = studio_publish.offer(db, user, post, [str(alpha.id)])

    assert made is None and [r.code for r in results] == ["already_publishing"]
