"""A social account connected on Postory Cloud, in this copy: the cloud sends its posts, this copy never does."""

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.models.post import Post
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.services.cloud_link import sync
from app.services.networks.registry import PROVIDERS
from app.services.posts import repeat
from tests.factories import make_connection, make_post, make_publish_task, make_scheduled_post
from tests.support.cloud_home import home, soon  # noqa: F401  (fixture import)
from tests.support.concurrency import RACE_MARKS
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = RACE_MARKS


@pytest.fixture()
def sends(monkeypatch):
    """Every attempt to call a network from here."""
    asked = []

    async def publish(*a, **k):
        asked.append(k.get("platform"))
        raise AssertionError("this copy sent a post of the cloud's account")

    monkeypatch.setattr("app.tasks.publisher.scheduled.publish_part", publish)
    monkeypatch.setattr("app.tasks.publisher.direct.publish_part", publish)
    monkeypatch.setattr("app.tasks.publisher.publish_scheduled_post.delay", lambda row_id: asked.append(row_id))
    return asked


@pytest.fixture()
def kicked(monkeypatch):
    asked = []
    monkeypatch.setattr("app.services.cloud_link.sync.kick", lambda db, user_id: asked.append(str(user_id)))
    return asked


def age(home, table, row_id, column, minutes=60):  # noqa: F811
    home.db.execute(text(f"UPDATE {table} SET {column} = now() - interval '{minutes} minutes' WHERE id = :i"),
                    {"i": str(row_id)})
    home.db.commit()


def test_the_scheduler_leaves_its_posts_to_the_cloud(home, sends, monkeypatch):  # noqa: F811
    from app.config import settings
    from app.tasks.scheduler import _run_check_due_posts

    monkeypatch.setattr(settings, "plan_enforcement_enabled", False)
    own = make_connection(home.db, home.user, platform="bluesky")
    home.db.commit()
    _, theirs = home.schedule(home.cloud.main, at=soon(-5))
    _, stuck = home.schedule(home.cloud.main, "on its way", at=soon(-30))
    _, mine = home.schedule(own.id, at=soon(-5))
    home.db.execute(text("ALTER TABLE scheduled_posts DISABLE TRIGGER USER"))
    home.db.execute(text("UPDATE scheduled_posts SET status = 'publishing', updated_at = now() - interval '1 hour' "
                         "WHERE id = :i"), {"i": str(stuck.id)})
    home.db.execute(text("ALTER TABLE scheduled_posts ENABLE TRIGGER USER"))
    home.db.commit()
    _run_check_due_posts()
    assert sends == [str(mine.id)]
    assert home.get(ScheduledPost, theirs.id).status == "pending"
    assert home.get(ScheduledPost, stuck.id).status == "publishing"


def test_a_dead_sign_in_there_fails_nothing_here(home):  # noqa: F811
    from app.services.dead_connection_deliveries import fail_due_deliveries_on_dead_connections

    home.cloud.accounts[0]["problem"] = "needs_reconnect"
    _, row = home.schedule(home.cloud.main, at=soon(-5))
    home.sync()
    assert home.connection(home.cloud.main).token_status == "expired"
    assert fail_due_deliveries_on_dead_connections(home.db, datetime.now(timezone.utc)) == 0
    assert home.get(ScheduledPost, row.id).status != "failed"


def test_publish_now_hands_a_scheduled_post_over_at_this_moment(home, sends, kicked):  # noqa: F811
    from app.tasks.publisher.scheduled import publish_scheduled_post

    _, row = home.schedule(home.cloud.main, at=soon(600))
    home.db.execute(text("UPDATE scheduled_posts SET status = 'publishing' WHERE id = :i"), {"i": str(row.id)})
    home.db.commit()
    assert publish_scheduled_post.run(str(row.id)) == {"status": "handed_over"}
    now = home.get(ScheduledPost, row.id)
    assert now.status == "pending" and abs(now.scheduled_at - datetime.now(timezone.utc)) < timedelta(minutes=1)
    assert kicked == [str(home.user.id)] and sends == []


def test_a_direct_publish_is_handed_over_and_waited_for(home, sends, kicked):  # noqa: F811
    from app.tasks.publisher import publish_post_task
    from app.tasks.publisher.reaper import reap_stale_publish_tasks

    post = make_post(home.db, home.user, content="now", social_connection_id=uuid.UUID(home.cloud.main))
    task = make_publish_task(home.db, home.user, post=post, connection=home.connection(home.cloud.main),
                             platform="threads", status="pending", created_via="web")
    home.db.commit()
    said = publish_post_task.run(
        user_id=str(home.user.id), post_id=str(post.id), platform="threads", connection_id=home.cloud.main,
        text="now", publish_task_id=str(task.id))
    assert said == {"status": "handed_over"} and kicked == [str(home.user.id)] and sends == []
    age(home, "publish_tasks", task.id, "attempt_started_at")
    reap_stale_publish_tasks()
    assert home.get(PublishTask, task.id).status == "publishing"


def test_what_an_app_may_not_send_any_more_is_not_handed_over(home, monkeypatch):  # noqa: F811
    from app.services.publish.mcp_authorization import DENIAL_PAUSED

    post, row = home.schedule(home.cloud.main, at=soon(60))
    home.sync()
    assert home.cloud.docs[("post", str(post.id))]["deliveries"]
    home.db.execute(text("UPDATE scheduled_posts SET scheduled_at = :t WHERE id = :i"), {"t": soon(5), "i": str(row.id)})
    home.db.commit()
    monkeypatch.setattr("app.services.publish.mcp_authorization.mcp_delivery_denial", lambda db, sp: DENIAL_PAUSED)
    home.sync(2)
    assert home.get(ScheduledPost, row.id).status == "skipped"
    assert home.cloud.docs[("post", str(post.id))]["deliveries"] == []


def test_what_needs_its_token_is_not_offered(home):  # noqa: F811
    theirs = home.connection(home.cloud.account("x")) or home.sync() or home.connection(home.cloud.accounts[-1]["id"])
    x = PROVIDERS["x"]
    assert x.capability_state(theirs, "delete") == x.capability_state(theirs, "analytics") == "not_available_yet"
    assert x.capability_state(theirs, "thread") == x.capability_state(theirs, "auto_plug_reply") == "available"
    from app.services.x_data.refresh import ensure_refreshable

    with pytest.raises(HTTPException) as refused:
        ensure_refreshable(theirs)
    assert refused.value.code == "account_on_postory_cloud"


def test_it_can_be_scheduled_unless_its_sign_in_is_dead_there(home):  # noqa: F811
    from app.services.schedule_token_check import verify_schedule_tokens

    there = home.cloud.account("x")
    home.sync()
    verify_schedule_tokens(home.db, [home.connection(there)])
    home.cloud.accounts[-1]["problem"] = "needs_reconnect"
    home.sync()
    with pytest.raises(HTTPException) as refused:
        verify_schedule_tokens(home.db, [home.connection(there)])
    assert refused.value.detail == "Reconnect @anna on Postory Cloud before publishing"


def test_its_token_is_never_refreshed_or_probed_here(home, monkeypatch):  # noqa: F811
    from app.services import schedule_token_check

    async def network(*a, **k):
        raise AssertionError("no network call for an account Postory Cloud holds")

    monkeypatch.setattr(schedule_token_check, "_probe_threads", network)
    monkeypatch.setattr(schedule_token_check, "_refresh_if_due", network)
    there = home.cloud.account("threads")
    home.sync()
    schedule_token_check.verify_schedule_tokens(home.db, [home.connection(there)])


def test_it_is_connected_and_disconnected_only_there(home):  # noqa: F811
    from app.services.social_account_ownership import claim_social_account

    theirs = home.connection(home.cloud.main)
    with pytest.raises(HTTPException) as refused:
        claim_social_account(home.db, user_id=home.user.id, platform="threads", platform_user_id=theirs.platform_user_id)
    assert refused.value.code == "account_on_postory_cloud"

    from fastapi import BackgroundTasks

    from app.api.routes.connectors import disconnect

    with pytest.raises(HTTPException) as refused:
        asyncio.run(disconnect(theirs.id, BackgroundTasks(), home.user, home.db))
    assert refused.value.code == "account_on_postory_cloud" and home.connection(home.cloud.main) is not None


def test_its_boards_are_read_and_made_there(home, monkeypatch):  # noqa: F811
    from app.services.cloud_link import choices
    from app.services.cloud_link.client import Refused
    from app.services.connectors import pinterest

    there = home.cloud.account("pinterest")
    home.sync()
    asked = []

    class Boards:
        def __init__(self, url, key):
            pass

        def call(self, method, path, *, json=None, params=None):
            asked.append((method, path, json))
            if json and json["label"] == "bad":
                raise Refused(401, "cloud_key_refused", "This key was revoked.")
            return {"options": [{"value": "1", "label": "Trips"}]} if method == "GET" else {"choice": {"value": "2", "label": "New"}}

    monkeypatch.setattr(choices, "Cloud", Boards)
    account = home.connection(there)
    assert asyncio.run(pinterest.list_boards(home.db, account)) == [{"value": "1", "label": "Trips"}]
    assert asyncio.run(pinterest.create_board(home.db, account, "New"))["value"] == "2"
    assert asked[1] == ("POST", f"/accounts/{there}/choices/board_id", {"label": "New"})
    with pytest.raises(HTTPException) as refused:
        asyncio.run(pinterest.create_board(home.db, account, "bad"))
    assert (refused.value.status_code, refused.value.code) == (409, "cloud_key_refused")


def test_its_series_is_copied_there_and_never_mixed_with_accounts_here(home):  # noqa: F811
    own = make_connection(home.db, home.user, platform="bluesky")
    home.db.commit()
    post, _ = home.schedule(home.cloud.main, at=soon(60 * 5))
    repeat.set_repeat(home.db, home.user, post.id, "1d", None)
    assert repeat.spawn_one(home.db, post.id) is None
    assert home.db.query(Post).filter_by(repeat_source_id=post.id).count() == 0
    series = home.get(Post, post.id)
    repeat.refuse_in_series(series, [home.connection(home.cloud.main)])
    with pytest.raises(HTTPException) as refused:
        repeat.refuse_in_series(series, [home.connection(own.id)])
    assert refused.value.code == "repeat_mixed_accounts"

    mixed, _ = home.schedule(home.cloud.main, at=soon(60 * 5))
    make_scheduled_post(home.db, home.user, mixed, home.connection(own.id), scheduled_at=soon(60 * 5))
    home.db.commit()
    with pytest.raises(HTTPException) as refused:
        repeat.set_repeat(home.db, home.user, mixed.id, "1d", None)
    assert refused.value.code == "repeat_mixed_accounts"


def test_its_plugs_run_there(home):  # noqa: F811
    from app.models.post_plug_run import PostPlugRun
    from app.services.plugs.runs import start_for_delivery

    post, row = home.schedule(home.cloud.main, plug_min_likes=5, plug_reply="Read more", plug_window_minutes=60)
    home.db.execute(text("UPDATE scheduled_posts SET platform_post_id = '1', published_at = now() WHERE id = :i"),
                    {"i": str(row.id)})
    home.db.commit()
    start_for_delivery(home.db, home.get(ScheduledPost, row.id))
    assert home.db.query(PostPlugRun).filter_by(post_id=post.id).count() == 0


def test_a_change_here_is_an_exchange_due_and_a_link_in_trouble_waits(home):  # noqa: F811
    home.sync(2)
    assert home.user.id not in sync.due(home.db)
    make_post(home.db, home.user, content="new")
    home.db.commit()
    assert home.user.id in sync.due(home.db)
    home.sync(2)
    home.cloud.key_stopped = True
    home.sync()
    make_post(home.db, home.user, content="newer")
    home.db.commit()
    assert home.user.id not in sync.due(home.db)
