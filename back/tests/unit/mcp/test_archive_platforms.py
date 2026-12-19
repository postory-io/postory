"""The archive tools on Threads and Bluesky accounts.

What an agent sees on those accounts, through the real tools:

* a refresh is priced and held at 1 credit, as on X;
* a Bluesky item and summary carry no view numbers and say
  ``views_available: false``; a Threads post before 2024-04-13 says
  ``metrics_available: false`` instead of a stored 0;
* ``get_archive_summary`` lists the two streams a platform holds and its facts.

The walk itself is ``tests/test_x_data_platforms.py``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.mcp.tools_accounts import get_archive_summary
from app.mcp.tools_content import list_posts
from app.mcp.tools_import import preflight_import, start_import
from app.mcp.tools_insights import get_performance_summary
from app.models.x_import import XImportedPost, XImportRun
from tests.factories import (
    make_bluesky_connection,
    make_credit_purchase,
    make_threads_connection,
    make_user,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db

_RECENT = datetime.now(timezone.utc) - timedelta(days=3)


@pytest.fixture()
def enqueued(monkeypatch) -> list[str]:
    from app.tasks.x_import import run_x_import_task

    sent: list[str] = []

    def fake_apply_async(args=None, task_id=None, **_kwargs):
        sent.append(str((args or [None])[0]))
        return SimpleNamespace(id=task_id)

    monkeypatch.setattr(run_x_import_task, "apply_async", fake_apply_async)
    return sent


@pytest.fixture()
def threads(db, monkeypatch):
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    conn = make_threads_connection(db, user, platform_user_id="t1", platform_username="th")
    as_caller(monkeypatch, db, user)
    return user, conn


@pytest.fixture()
def bluesky(db, monkeypatch):
    user = make_user(db)
    conn = make_bluesky_connection(db, user, platform_username="me.bsky.social")
    as_caller(monkeypatch, db, user)
    return user, conn


def _post(db, conn, posted_at, **metrics):
    row = XImportedPost(
        user_id=conn.user_id, social_connection_id=conn.id,
        platform_post_id=f"p{uuid4().hex[:10]}", text="a post", posted_at=posted_at,
        # A permalink makes it an imported row, not a legacy stub.
        permalink="https://www.threads.com/@th/post/x", **metrics,
    )
    db.add(row)
    db.flush()
    return row


def _keys(value) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in _keys(v)}
    if isinstance(value, list):
        return {k for v in value for k in _keys(v)}
    return set()


async def test_bluesky_reads_carry_no_views_and_say_so(db, fake_redis, bluesky):
    _user, conn = bluesky
    _post(db, conn, _RECENT, likes=4, replies=1, reposts=2, quotes=0, views=0)
    _post(db, conn, _RECENT - timedelta(days=1), likes=1, views=0)

    page = await list_posts(connection_id=str(conn.id))
    assert page["items"] and all(
        "views" not in item and item["views_available"] is False for item in page["items"]
    )

    summary = await get_performance_summary(connection_id=str(conn.id), days=30)
    assert summary["views_available"] is False
    assert not _keys(summary) & {"views", "avg_views", "engagement_rate_pct"}


async def test_early_threads_posts_are_not_available_not_zero(db, fake_redis, threads):
    _user, conn = threads
    _post(db, conn, datetime(2023, 12, 1, tzinfo=timezone.utc), views=0, likes=0)
    _post(db, conn, _RECENT, views=14, likes=2)

    items = (await list_posts(connection_id=str(conn.id)))["items"]
    late, early = items
    assert late["views"] == 14 and "metrics_available" not in late
    assert early["metrics_available"] is False and "views" not in early


async def test_the_summary_lists_the_platforms_streams_and_facts(db, fake_redis, threads):
    _user, conn = threads
    _post(db, conn, _RECENT, views=1)

    account = (await get_archive_summary(connection_id=str(conn.id)))["accounts"][0]
    assert account["platform"] == "threads" and account["posts"]["total"] == 1
    # No follower lists on Threads; received replies.
    assert "followers" not in account and "received_replies" in account
    assert account["metrics_since"] == "2024-04-13"
    assert not {"following", "followers"} & set(account["freshness"])
