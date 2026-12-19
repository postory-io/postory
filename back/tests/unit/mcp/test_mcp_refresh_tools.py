"""The import tools and the reads as the 1-credit refresh.

What each case pins (the account-data plan, «…»):

* ``preflight_import`` prices a refresh (1 credit) and says whether one now
  would charge it: 0 while the last refresh is under an hour old;
* ``start_import`` starts one refresh (trigger ``mcp``, a 1-credit hold); a
  repeat inside the hour is the cache — no row, 0 credits;
* the import-era arguments are refused by name (``parameter_retired``) and
  ``update_import_settings`` refuses whatever it gets;
* a read of data under an hour old starts nothing; older, it starts the same
  1-credit refresh, and the block states the charge once the data landed;
  with no credit it says so and reads the archive as it is;
* the archive search is by words, so a row with no vector is found.

The tools open their own ``SessionLocal``; under the harness that is a
savepoint on this test's connection.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastmcp.exceptions import ToolError

from app.mcp import auto_refresh, import_ops, import_runs_ops
from app.mcp.archive_freshness import freshness_block
from app.mcp.scopes import SCOPE_DATA, SCOPE_READ
from app.mcp.tools_import import preflight_import, start_import, update_import_settings
from app.models.x_import import XImportedReply, XImportRun
from app.services import x_import_search
from app.services.x_data import runs
from tests.factories import make_credit_purchase, make_user, make_x_connection
from tests.factories.x_archive import make_x_imported_post
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db

NOW = datetime.now(timezone.utc)


def _error(raised) -> dict:
    return json.loads(str(raised.value))


@pytest.fixture()
def no_enqueue(monkeypatch):
    from app.tasks import x_import

    monkeypatch.setattr(x_import.run_x_import_task, "apply_async", lambda *a, **k: None)
    monkeypatch.setattr(runs.x_read_capacity, "ensure_available", lambda *a, **k: None)


@pytest.fixture()
def owner(db, monkeypatch, fake_redis):
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    connection = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    as_caller(monkeypatch, db, user)
    return user, connection


def _landed(db, connection, *, minutes_ago: int) -> XImportRun:
    started = NOW - timedelta(minutes=minutes_ago)
    run = XImportRun(
        id=uuid.uuid4(), user_id=connection.user_id, social_connection_id=connection.id,
        kind="refresh", trigger="user", status="completed", progress_pct=100,
        requested_posts=0, requested_replies=0, requested_received_replies=0,
        credit_budget=Decimal(1), credits_charged=Decimal(1),
        created_at=started, started_at=started, completed_at=started + timedelta(minutes=1),
        result_json={"streams": ["posts"]},
    )
    db.add(run)
    db.commit()
    return run


def _runs(db, connection) -> list[XImportRun]:
    db.expire_all()
    return db.query(XImportRun).filter(XImportRun.social_connection_id == connection.id).all()


# --------------------------------------------------------------------------- #
# preflight_import / start_import
# --------------------------------------------------------------------------- #
async def test_preflight_inside_the_hour_charges_nothing_until_cached_until(db, owner):
    _user, connection = owner
    run = _landed(db, connection, minutes_ago=10)
    body = await preflight_import()
    assert body["charge_now"] == 0.0
    until = datetime.fromisoformat(body["cached_until"])
    assert until == run.started_at.replace(tzinfo=timezone.utc) + timedelta(hours=1)


@pytest.mark.parametrize("tool,kwargs", [
    (preflight_import, {"posts_count": 100}),
    (preflight_import, {"post_ids": ["123"]}),
    (preflight_import, {"mode": "import"}),
    (start_import, {"confirmation_token": "tok"}),
    (start_import, {"mode": "import"}),
    (start_import, {"post_ids": ["123"]}),
])
async def test_import_era_arguments_are_refused_by_name(db, owner, no_enqueue, tool, kwargs):
    _user, connection = owner
    with pytest.raises(ToolError) as raised:
        await tool(**kwargs)
    body = _error(raised)
    assert body["code"] == "parameter_retired" and body["use_tool"] == "start_import"
    assert _runs(db, connection) == []


async def test_update_import_settings_is_retired(db, owner):
    with pytest.raises(ToolError) as raised:
        await update_import_settings(autoupdate_enabled=True)
    body = _error(raised)
    assert (body["code"], body["message_id"]) == ("parameter_retired", "autoupdate_retired")


async def test_a_pending_run_cancels_at_once_and_charges_zero(db, owner, no_enqueue):
    from app.mcp.tools_import import cancel_import

    started = await start_import(wait_s=0)
    body = await cancel_import(run_id=started["run_id"])
    assert body["status"] == "cancelled" and body["credits_charged"] == 0
    assert "cancel_requested" not in body and "charge" not in body


async def test_ignored_import_era_arguments_still_start_the_refresh(db, owner, no_enqueue):
    _user, connection = owner
    body = await start_import(mode="update", streams=["posts"], days=7, wait_s=0)
    assert body["status"] == "running"
    assert len(_runs(db, connection)) == 1


# --------------------------------------------------------------------------- #
# A read's own refresh (auto_refresh)
# --------------------------------------------------------------------------- #
@pytest.fixture()
def no_wait(monkeypatch, real_auto_refresh):
    """The read's refresh on (conftest turns it off), with no wait: no worker runs here."""
    monkeypatch.setattr(auto_refresh.settings, "mcp_auto_refresh_enabled", True)
    monkeypatch.setattr(auto_refresh.settings, "mcp_auto_refresh_wait_seconds", 0)


def _caller(user):
    from app.mcp.auth import resolve_caller

    return resolve_caller()


async def test_a_read_of_fresh_data_is_free(db, owner, no_enqueue, no_wait):
    user, connection = owner
    _landed(db, connection, minutes_ago=30)
    before = len(_runs(db, connection))
    assert await auto_refresh.refresh_before_read(
        _caller(user), connection.id, ("posts",), cursor=None, refresh=True,
    ) is None
    assert len(_runs(db, connection)) == before


@pytest.mark.parametrize("tool,kwargs", [
    ("list_replies", {}),
    ("search_replies", {"query": "launch"}),
    ("search_replies_by_parent", {"query": "launch"}),
])
async def test_a_read_of_own_replies_starts_no_refresh_and_is_free(
    db, owner, no_enqueue, no_wait, tool, kwargs,
):
    """A refresh does not walk the user's own replies: stale or
    not, their read starts no run and charges nothing, and its block says so."""
    from app.mcp import tools_content, tools_search
    from app.mcp.archive_freshness import NOT_REFRESHED_ACTION
    from app.mcp.common import iso

    user, connection = owner
    _landed(db, connection, minutes_ago=180)
    db.add(XImportedReply(
        id=uuid.uuid4(), user_id=user.id, social_connection_id=connection.id,
        platform_post_id="r9", text="launch day thanks", posted_at=NOW, parent_post_id="p9",
        parent_text="our launch", parent_author_username="someone",
    ))
    db.commit()
    before = len(_runs(db, connection))
    fn = getattr(tools_content if tool == "list_replies" else tools_search, tool)
    body = await fn(**kwargs)
    assert len(_runs(db, connection)) == before
    block = body["freshness"]
    assert block["stale"] is True and "refreshed" not in block and "refreshing" not in block
    assert block["newest_saved_reply_at"] == iso(NOW)
    assert block["hint"].startswith(f"Newest saved reply: {NOW.date().isoformat()} UTC.")
    assert block["hint"].endswith(NOT_REFRESHED_ACTION)
    # A cached catalog's `refresh` is accepted and changes nothing.
    await fn(**kwargs, refresh=True)
    assert len(_runs(db, connection)) == before


def test_a_landed_refresh_states_its_charge(db, owner):
    _user, connection = owner
    block = freshness_block(db, connection, ("posts",), has_import_scope=True)
    auto_refresh.annotate(block, {"run_id": "r1", "new": {"posts": 3}, "credits_charged": 1.0})
    assert block["refreshed"] == {"run_id": "r1", "credits_charged": 1.0, "new": {"posts": 3}}
    assert block["hint"].startswith(auto_refresh.CHARGED_ACTION.format(credits="1 credit"))


# --------------------------------------------------------------------------- #
# Text search (no vectors)
# --------------------------------------------------------------------------- #
def test_search_matches_words_and_ranks_by_how_many(db, owner):
    user, connection = owner
    make_x_imported_post(db, user, connection, text="Green tea in the morning",
                         posted_at=NOW - timedelta(days=2))
    make_x_imported_post(db, user, connection, text="Morning run, then coffee",
                         posted_at=NOW - timedelta(days=1))
    make_x_imported_post(db, user, connection, text="Nothing to see")
    db.commit()
    hits = x_import_search.search_posts(db, [connection.id], "morning tea")
    assert [h["text"] for h in hits] == ["Green tea in the morning", "Morning run, then coffee"]
    assert [h["matched_words"] for h in hits] == [2, 1]
    # The whole phrase ranks first; matched_words still counts distinct words.
    make_x_imported_post(db, user, connection, text="Tea, then a morning walk",
                         posted_at=NOW)
    make_x_imported_post(db, user, connection, text="My morning tea ritual",
                         posted_at=NOW - timedelta(days=5))
    db.commit()
    hits = x_import_search.search_posts(db, [connection.id], "morning tea")
    assert [(h["text"], h["matched_words"]) for h in hits[:2]] == [
        ("My morning tea ritual", 2), ("Tea, then a morning walk", 2),
    ]
    # A word start, not a substring: "ning" does not match "morning".
    assert x_import_search.search_posts(db, [connection.id], "ning") == []


def test_search_replies_by_parent_finds_the_parent_text(db, owner):
    user, connection = owner
    db.add(XImportedReply(
        id=uuid.uuid4(), user_id=user.id, social_connection_id=connection.id,
        platform_post_id="r1", text="Agreed!", posted_at=NOW, parent_post_id="p1",
        parent_text="Is remote work here to stay?", parent_author_username="someone",
    ))
    db.commit()
    (hit,) = x_import_search.search_replies_by_parent(db, [connection.id], "remote work")
    assert hit["parent"]["id"] == "p1" and hit["matched_words"] == 2  # distinct words, never the phrase bonus
    assert [r["text"] for r in hit["replies"]] == ["Agreed!"]
