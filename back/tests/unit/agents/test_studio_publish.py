"""Publish now from a Studio chat on the real database.

``services/studio_publish`` runs the AI apps' own publish code
(``publish_ops.preflight_body`` / ``dispatch_confirmed``) with the Studio
principal against this test's savepoint. ``publish_post_task.delay`` is recorded,
never queued, so no platform is called; the per-account pace decision is stubbed
off (the account lock is still taken) as in ``tests/unit/mcp/conftest.py``. No
model is called.

What it holds: a publish goes out at once to every account, each with its own spend
token no AI app can spend; one refused account never holds back the others; accounts
the balance does not cover together publish nothing; an account posted to minutes ago
still publishes, while an AI app is refused by the pace; a post queued there already
publishes that delivery, never a second copy.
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


def test_a_publish_goes_out_to_every_account_at_once(db, pair, sent):
    user, alpha, beta = pair
    user.mcp_require_browser_approval = True  # an AI app's setting: it never holds the user's own chat
    post = _post(db, user, alpha)

    out = studio_publish.publish(db, user, post, [str(alpha.id), str(beta.id)], session_post_id="p1")

    assert [r.code for r in out] == ["publishing"], out
    assert (out[0].post_id, out[0].session_post_id) == (str(post.id), "p1")
    db.expire_all()
    rows = db.query(PublishTask).all()
    assert {str(r.social_connection_id) for r in rows} == {str(alpha.id), str(beta.id)}
    assert all(r.created_via == "chat" and r.mcp_grant_id is None for r in rows)
    assert sorted(out[0].params["publish_task_ids"]) == sorted(str(r.id) for r in rows)
    assert sorted(out[0].params["task_ids"]) == sorted(r.celery_task_id for r in rows)  # what the card polls
    assert sorted(sent) == sorted(str(r.id) for r in rows)
    assert "token" not in repr(out)


def test_asked_again_while_it_goes_out_sends_no_second_copy(db, pair, sent):
    user, alpha, _beta = pair
    post = _post(db, user, alpha)
    studio_publish.publish(db, user, post, [str(alpha.id)])

    again = studio_publish.publish(db, user, post, [str(alpha.id)])

    assert not any(r.ok for r in again), again
    assert db.query(PublishTask).count() == 1 and len(sent) == 1


def test_one_refused_account_never_holds_back_the_other(db, pair, sent):
    user, alpha, beta = pair
    post = _post(db, user, alpha)
    post.per_connection_settings = {str(beta.id): {"target": True, "parts_override": ["x" * 30_000]}}
    db.commit()

    went, refused = studio_publish.publish(db, user, post, [str(alpha.id), str(beta.id)])

    assert (went.code, went.connection_ids) == ("publishing", [str(alpha.id)])
    assert (refused.code, refused.connection_ids) == ("preflight_failed", [str(beta.id)]) and refused.issues
    assert len(sent) == 1


def test_a_studio_token_is_never_an_ai_apps(db, pair, sent):
    """An MCP caller holding a Studio token (it never leaves the server) cannot spend it."""
    from app.mcp import publish_ops
    from app.mcp.errors import McpFailure

    user, alpha, _beta = pair
    post = _post(db, user, alpha)
    body = publish_ops.preflight_body(db, studio_publish._principal(user), user, post, alpha)
    ai_app = SimpleNamespace(grant_id=None, created_via="mcp", in_app=False)

    with pytest.raises(McpFailure) as raised:
        publish_ops.verify_token(ai_app, user, post, alpha, token=body["confirmation_token"], kind="publish")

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


def test_a_recent_post_never_holds_the_users_own_publish(db, pair, sent, posted_3_min_ago):
    user, alpha, beta = pair
    post = _post(db, user, alpha)

    out = studio_publish.publish(db, user, post, [str(alpha.id), str(beta.id)])

    assert [r.code for r in out] == ["publishing"], out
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


def test_a_queued_post_publishes_that_delivery(db, pair, sent, fired):
    from app.models.scheduled_post import ScheduledPost

    user, alpha, _beta = pair
    post, row = _queued(db, user, alpha)

    out = studio_publish.publish(db, user, post, [str(alpha.id)], session_post_id="p1")

    assert [r.code for r in out] == ["publishing"], out  # was: conflict, a dead end
    assert out[0].scheduled_post_ids == [str(row.id)] and out[0].connection_ids == [str(alpha.id)]
    db.expire_all()
    assert db.get(ScheduledPost, row.id).status == "publishing"
    assert fired == [str(row.id)] and sent == [] and db.query(PublishTask).count() == 0  # no second copy
    assert db.query(ScheduledPost).filter(ScheduledPost.post_id == post.id).count() == 1


def test_a_reminded_post_is_queued_too_and_one_mixed_with_an_unqueued_account_publishes_both(
        db, pair, sent, fired):
    from app.models.scheduled_post import ScheduledPost

    user, alpha, beta = pair
    post, row = _queued(db, user, alpha, status="reminded")

    out = studio_publish.publish(db, user, post, [str(alpha.id), str(beta.id)])

    assert [r.code for r in out] == ["publishing"], out
    assert sorted(out[0].connection_ids) == sorted([str(alpha.id), str(beta.id)])
    db.expire_all()
    assert db.get(ScheduledPost, row.id).status == "publishing" and fired == [str(row.id)]
    [task] = db.query(PublishTask).all()
    assert str(task.social_connection_id) == str(beta.id) and sent == [str(task.id)]


def test_a_post_already_going_out_says_so_never_a_conflict(db, pair, sent, fired):
    user, alpha, _beta = pair
    post, _row = _queued(db, user, alpha, status="publishing")

    out = studio_publish.publish(db, user, post, [str(alpha.id)])

    assert [r.code for r in out] == ["already_publishing"] and sent == [] and fired == []
