"""What the delivery reads tell an agent — gaps a live end-to-end run found.

Each case is a question a user asked that the tools could not answer in one
call, or answered wrongly:

* "what do I have scheduled?" — ``list_scheduled`` carried only ``post_id``, so
  every item needed a ``get_draft``. It now carries part-1 ``text`` and
  ``part_count`` from the copy the delivery actually sends;
* "what failed recently?" / "links to what Postory published" — ``failed`` and
  ``all`` read oldest first, and there was no ``published``. History now reads
  newest first, and a cursor is only valid for the ordering that issued it;
* "when does this go out?" — a scheduled summary showed ``event_date`` (the
  calendar slot), not the delivery time;
* "where is the post that went out?" — ``get_draft.schedules[]`` had no link;
* a second ``cancel_scheduled`` said a bare ``not_found``;
* the preflight's credit balance was a raw float sum.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastmcp.exceptions import ToolError

from app.mcp import confirm_store
from tests.factories import make_post, make_scheduled_post
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._publish_support import (  # noqa: F401  (fixture imports)
    _error,
    _soon,
    _token,
    dispatched,
    solo,
)

pytestmark = pytest.mark.db

_BASE = datetime.now(timezone.utc) + timedelta(days=3)


def _at(hours: int) -> datetime:
    """Distinct, explicit delivery times — never a transaction-clock tie."""
    return _BASE + timedelta(hours=hours)


# --------------------------------------------------------------------------- #
# list_scheduled — content
# --------------------------------------------------------------------------- #
async def test_list_scheduled_carries_the_copy_it_sends(db, fake_redis, solo):
    from app.mcp.tools_publish import list_scheduled

    user, connection, _grant = solo
    long_post = make_post(db, user, content="y" * 200, status="scheduled")
    make_scheduled_post(db, user, post=long_post, connection=connection, scheduled_at=_at(1))
    # A confirmed snapshot wins over the draft: it is what goes out.
    bound = make_post(db, user, content="edited since", status="scheduled")
    make_scheduled_post(
        db, user, post=bound, connection=connection, scheduled_at=_at(2),
        resolved_parts=[{"text": "approved", "media_ids": []}, {"text": "two", "media_ids": []}],
    )
    db.commit()

    items = (await list_scheduled())["items"]
    first, second = items
    assert first["text"] == "y" * 140 and first["text_truncated"] is True
    assert first["part_count"] == 1
    assert second["text"] == "approved" and second["part_count"] == 2
    assert "text_truncated" not in second


# --------------------------------------------------------------------------- #
# list_scheduled — ordering, published, cursors
# --------------------------------------------------------------------------- #
async def test_history_reads_newest_first_and_the_queue_soonest_first(
    db, fake_redis, solo
):
    from app.mcp.tools_publish import list_scheduled

    user, connection, _grant = solo

    def row(status, hours, **kw):
        return make_scheduled_post(
            db, user, post=make_post(db, user), connection=connection,
            status=status, scheduled_at=_at(hours), **kw,
        )

    old_fail, new_fail = row("failed", 1), row("failed", 5)
    live = row("published", 3, platform_post_url="https://x.com/me/status/1")
    soon, later = row("pending", 7), row("pending", 9)
    db.commit()

    def ids(body):
        return [item["id"] for item in body["items"]]

    assert ids(await list_scheduled(status="active")) == [str(soon.id), str(later.id)]
    assert ids(await list_scheduled(status="all")) == [
        str(later.id), str(soon.id), str(new_fail.id), str(live.id), str(old_fail.id),
    ]
    published_page = await list_scheduled(status="published")
    published = published_page["items"]
    assert [i["permalink"] for i in published] == ["https://x.com/me/status/1"]
    # The scheduled history names the durable source for publish-now posts.
    assert "list_published" in published_page["note"]
    assert "note" not in await list_scheduled(status="active")

    # A descending page continues descending.
    page = await list_scheduled(status="failed", limit=1)
    assert ids(page) == [str(new_fail.id)] and page["has_more"] is True
    rest = await list_scheduled(status="failed", limit=1, cursor=page["next_cursor"])
    assert ids(rest) == [str(old_fail.id)] and rest["has_more"] is False

    # A cursor belongs to its ordering: replaying it elsewhere would skip rows.
    with pytest.raises(ToolError) as raised:
        await list_scheduled(status="active", cursor=page["next_cursor"])
    assert _error(raised)["code"] == "bad_cursor"


async def test_scheduled_range_includes_final_date_and_binds_the_cursor(
    db, fake_redis, solo
):
    from app.mcp.tools_publish import list_scheduled

    user, connection, _grant = solo
    def row(at):
        return make_scheduled_post(
            db, user, post=make_post(db, user), connection=connection,
            status="published", scheduled_at=at,
        )

    first = row(datetime(2026, 10, 16, tzinfo=timezone.utc))
    middle = row(datetime(2026, 10, 20, 12, tzinfo=timezone.utc))
    last = row(datetime(2026, 10, 30, 23, 59, tzinfo=timezone.utc))
    row(datetime(2026, 10, 31, tzinfo=timezone.utc))
    db.commit()

    page = await list_scheduled(status="all", since="2026-10-16", until="2026-10-30", limit=1)
    assert page["period"] == {"since": "2026-10-16", "until": "2026-10-30"}
    assert [i["id"] for i in page["items"]] == [str(last.id)]
    assert page["has_more"] and "list_published" in page["note"]
    rest = await list_scheduled(status="all", since="2026-10-16", until="2026-10-30",
                                limit=2, cursor=page["next_cursor"])
    assert [i["id"] for i in rest["items"]] == [str(middle.id), str(first.id)]
    assert not rest["has_more"] and "note" not in rest

    exclusive = await list_scheduled(status="all", since="2026-10-16",
                                     until="2026-10-30T00:00:00Z")
    assert [i["id"] for i in exclusive["items"]] == [str(middle.id), str(first.id)]
    for changed in ({"until": "2026-10-31"}, {"until": None}, {"status": "published"}):
        args = {"status": "all", "since": "2026-10-16", "until": "2026-10-30",
                "cursor": page["next_cursor"], **changed}
        with pytest.raises(ToolError) as raised:
            await list_scheduled(**args)
        assert _error(raised)["code"] == "bad_cursor"

    for invalid in ({"since": "2026-10-31", "until": "2026-10-30"},
                    {"since": "yesterday"}):
        with pytest.raises(ToolError) as raised:
            await list_scheduled(**invalid)
        assert _error(raised)["code"] == "invalid_argument"


async def test_an_empty_range_says_when_the_next_queued_post_goes_out(db, fake_redis, solo):
    """The calendar opened on an empty week; the answer names the
    next queued post's time, so the card opens on its week."""
    from app.mcp.tools_publish import list_scheduled

    user, connection, _grant = solo
    at = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=20)
    for status, when in (("pending", at + timedelta(days=5)), ("pending", at), ("cancelled", at - timedelta(days=8))):
        make_scheduled_post(db, user, post=make_post(db, user), connection=connection,
                            status=status, scheduled_at=when)
    db.commit()
    today = datetime.now(timezone.utc).date()
    week = {"since": today.isoformat(), "until": (today + timedelta(days=6)).isoformat()}

    body = await list_scheduled(**week)
    assert body["items"] == [] and datetime.fromisoformat(body["next_post_at"]) == at
    assert datetime.fromisoformat(body["next_post_at_local"]) == at
    # A range that holds it, one that is over and a list with no range name none.
    assert "next_post_at" not in await list_scheduled(since=today.isoformat(), until=(today + timedelta(days=40)).isoformat())
    past = {"since": (today - timedelta(days=9)).isoformat(), "until": (today - timedelta(days=3)).isoformat()}
    assert "next_post_at" not in await list_scheduled(**past)
    assert "next_post_at" not in await list_scheduled(status="failed", **week)


# --------------------------------------------------------------------------- #
# cancel twice
# --------------------------------------------------------------------------- #
async def test_a_second_cancel_says_where_to_look(db, fake_redis, solo):
    from app.mcp.tools_publish import cancel_scheduled, schedule_draft

    user, _connection, _grant = solo
    post = make_post(db, user)
    when = _soon(45)
    queued = await schedule_draft(
        post_id=str(post.id),
        scheduled_at=when,
    )
    await cancel_scheduled(scheduled_post_id=queued["scheduled_post_id"])

    with pytest.raises(ToolError) as raised:
        await cancel_scheduled(scheduled_post_id=queued["scheduled_post_id"])
    body = _error(raised)
    assert body["code"] == "not_found"
    assert "already be cancelled" in body["message"]
    assert "list_scheduled" in body["message"]


# --------------------------------------------------------------------------- #
# the wrong KIND of id (MCP Wave A F3)
# --------------------------------------------------------------------------- #
async def test_a_not_found_names_the_kind_of_id_it_was_given(db, fake_redis, solo):
    """A real id of the wrong kind said a bare ``not_found`` — the agent then
    hunted for a typo. Now the hint says which kind it is and where the right
    one comes from; digits are named an X post id; and a stranger's id is
    answered exactly as before, so the hint is no existence oracle."""
    from app.mcp.tools_drafts import get_draft
    from app.mcp.tools_publish import cancel_scheduled, get_publish_status
    from tests.factories import make_publish_task, make_user, make_x_connection

    user, connection, _grant = solo
    post = make_post(db, user, status="scheduled")
    queued = make_scheduled_post(db, user, post=post, connection=connection, scheduled_at=_at(1))
    task = make_publish_task(db, user, connection=connection, post=post)
    stranger = make_user(db)
    theirs = make_scheduled_post(
        db, stranger, post=make_post(db, stranger, status="scheduled"),
        connection=make_x_connection(db, stranger), scheduled_at=_at(2),
    )
    db.commit()

    async def refusal(call, **kwargs) -> dict:
        with pytest.raises(ToolError) as raised:
            await call(**kwargs)
        return _error(raised)

    as_draft = await refusal(get_draft, post_id=str(queued.id))
    assert as_draft["code"] == "not_found"
    assert "scheduled_post_id" in as_draft["hint"] and "get_publish_status" in as_draft["hint"]
    assert "publish task_id" in (await refusal(get_draft, post_id=str(task.id)))["hint"]

    as_delivery = await refusal(get_publish_status, task_id=str(post.id))
    assert "draft's post_id" in as_delivery["hint"] and "get_draft" in as_delivery["hint"]

    cancel_task = await refusal(cancel_scheduled, scheduled_post_id=str(task.id))
    assert cancel_task["code"] == "not_found"
    assert "cannot be cancelled" in cancel_task["hint"]
    cancel_post = await refusal(cancel_scheduled, scheduled_post_id=str(post.id))
    assert "list_scheduled" in cancel_post["hint"]

    digits = await refusal(get_draft, post_id="1700000000000000001")
    assert digits["code"] == "invalid_argument"
    assert "X post id" in digits["hint"] and "list_drafts" in digits["hint"]

    foreign = await refusal(get_draft, post_id=str(theirs.id))
    assert foreign["code"] == "not_found" and "hint" not in foreign


# --------------------------------------------------------------------------- #
# the draft reads
# --------------------------------------------------------------------------- #
async def test_a_scheduled_summary_says_when_it_goes_out(db, fake_redis, solo):
    from app.mcp.tools_drafts import list_drafts

    user, connection, _grant = solo
    slot = datetime(2026, 10, 1, tzinfo=timezone.utc)
    post = make_post(db, user, status="scheduled", event_date=slot)
    delivery = datetime(2026, 10, 10, 9, tzinfo=timezone.utc)
    make_scheduled_post(db, user, post=post, connection=connection, scheduled_at=delivery)
    make_post(db, user, content="plain draft")
    db.commit()

    (item,) = (await list_drafts(status="scheduled"))["items"]
    assert item["event_date"].startswith("2026-10-01")
    assert item["scheduled_at"] == "2026-10-10T09:00:00+00:00"

    (draft,) = (await list_drafts(status="draft"))["items"]
    assert "scheduled_at" not in draft


async def test_get_draft_schedules_carry_the_permalink(db, fake_redis, solo):
    from app.mcp.tools_drafts import get_draft

    user, connection, _grant = solo
    post = make_post(db, user, status="archived", social_connection_id=connection.id)
    make_scheduled_post(
        db, user, post=post, connection=connection, status="published",
        scheduled_at=_at(1), platform_post_url="https://x.com/me/status/42",
    )
    db.commit()

    (entry,) = (await get_draft(post_id=str(post.id)))["draft"]["schedules"]
    assert entry["permalink"] == "https://x.com/me/status/42"
    assert entry["handle"] == "me" and entry["platform"] == "x"
    assert entry["status"] == "published"


# --------------------------------------------------------------------------- #
# preflight cost
# --------------------------------------------------------------------------- #
