"""``bulk_deliveries`` with ``reschedule`` — one call, no token (
was: ``preview_bulk_deliveries`` / ``apply_bulk_deliveries``).

Before this action an AI app moved a scheduled post by cancelling it and
scheduling it again. That is not a re-time: it destroys the MCP provenance and
the approved price on the row (``publish_credits._delivery_cost`` reads
``confirmed_settings.credits_per_delivery`` and refuses a delivery without one)
and spends a second publish against the per-account pace. So what would be
invisible if this broke:

* the row is retimed IN PLACE — only ``scheduled_at`` moves, and nothing is
  charged;
* only a ``pending`` auto-publish delivery of THIS user, on an account this
  grant may target, can move; everything else is refused per item;
* a batch is one account: an item on a second account is refused alone;
* the pace is re-checked for the new time with this delivery's OWN slot left
  out, so moving a post five minutes never collides with itself;
* a batch is paced as one set: a shift or a swap of queued posts moves whole,
  and a row that stays keeps its place against the others;
* a row that moved between the check and the write is refused
  (``delivery_changed``) instead of being overwritten;
* "approve in browser" governs publishing only: a re-time goes through.

The tools open their own ``SessionLocal`` on this test's connection, so
``db.expire_all()`` is how this session sees what they wrote.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastmcp.exceptions import ToolError

from app.models.scheduled_post import ScheduledPost
from tests.factories import (
    make_connection,
    make_post,
    make_post_media,
    make_scheduled_post,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._publish_support import (  # noqa: F401  (fixture imports)
    _error,
    _soon,
    solo,
)

pytestmark = pytest.mark.db

APPROVED = {"credits_per_delivery": 1.5}


async def _refused(call) -> dict:
    with pytest.raises(ToolError) as raised:
        await call
    return _error(raised)


def _queued(db, user, connection, *, when, content="queued post", **kw):
    """One MCP-created delivery: provenance and approved price on the row."""
    post = make_post(db, user, content=content, status="scheduled")
    kw.setdefault("created_via", "mcp")
    kw.setdefault("confirmed_settings", dict(APPROVED))
    kw.setdefault("resolved_parts", [{"text": content, "media": []}])
    row = make_scheduled_post(db, user, post, connection, scheduled_at=when, **kw)
    db.commit()
    return row


def _at(minutes: int) -> datetime:
    return datetime.now(timezone.utc) + timedelta(minutes=minutes)


async def _move(items):
    from app.mcp.tools_bulk import bulk_deliveries

    return await bulk_deliveries(action="reschedule", items=items)


async def test_a_retime_moves_the_row_in_place_and_charges_nothing(db, fake_redis, solo):
    user, connection, _grant = solo
    row = _queued(db, user, connection, when=_at(120))
    target = _at(300)

    applied = await _move(
        [{"scheduled_post_id": str(row.id), "scheduled_at": target.isoformat()}]
    )

    assert (applied["applied"], applied["refused"]) == (1, 0)
    line = applied["results"][0]
    assert line["target_id"] == str(row.id)
    assert datetime.fromisoformat(line["scheduled_at"]) == target
    # Nothing is queued by a re-time, so the batch has no price at all.
    assert "credits" not in applied and "confirmation_token" not in applied
    db.expire_all()
    moved = db.get(ScheduledPost, row.id)
    assert moved.scheduled_at.replace(tzinfo=timezone.utc) == target
    # Everything else the row carries is what makes it THIS approved delivery.
    assert moved.status == "pending" and moved.mode == "auto"
    assert moved.created_via == "mcp"
    assert moved.confirmed_settings == APPROVED
    assert moved.resolved_parts == [{"text": "queued post", "media": []}]


@pytest.mark.parametrize(
    ("kind", "code"),
    [("published", "conflict"), ("cancelled", "conflict"), ("reminder", "conflict"),
     ("foreign_user", "not_found"), ("other_connection", "not_found")],
)
async def test_only_a_pending_auto_delivery_of_this_user_can_move(
    db, fake_redis, solo, kind, code, meta_preview
):
    user, connection, _grant = solo
    if kind == "foreign_user":
        other = make_user(db)
        row = _queued(
            db,
            other,
            make_x_connection(db, other, platform_user_id="9",
                              platform_username="them"),
            when=_at(120),
            content="theirs",
        )
    elif kind == "other_connection":
        # An off-platform account of the SAME user (Instagram; X, Threads,
        # Bluesky and LinkedIn are in scope): hidden exactly as a foreign id is
        # (`delivery_ops.run_cancel`'s rule).
        instagram = make_connection(db, user, platform="instagram", platform_user_id="7")
        row = _queued(db, user, instagram, when=_at(120), content="instagram one")
    elif kind == "reminder":
        row = _queued(db, user, connection, when=_at(120), mode="reminder")
    else:
        row = _queued(db, user, connection, when=_at(120), status=kind)
    stays = row.scheduled_at

    body = await _move(
        [{"scheduled_post_id": str(row.id), "scheduled_at": _soon(300)}]
    )

    assert (body["applied"], body["refused"]) == (0, 1)
    assert body["results"][0]["error"]["code"] == code
    db.expire_all()
    assert db.get(ScheduledPost, row.id).scheduled_at == stays


async def test_an_item_with_a_field_this_action_does_not_take_is_refused(
    db, fake_redis, solo
):
    user, connection, _grant = solo
    row = _queued(db, user, connection, when=_at(120))

    body = await _refused(_move([
        {"scheduled_post_id": str(row.id), "scheduled_at": _soon(300),
         "return_to_draft": False}
    ]))

    assert body["code"] == "invalid_argument"
    assert "not supported for this action" in body["message"]


async def test_the_same_delivery_twice_in_one_batch_is_refused(db, fake_redis, solo):
    user, connection, _grant = solo
    row = _queued(db, user, connection, when=_at(120))

    body = await _move([
        {"scheduled_post_id": str(row.id), "scheduled_at": _soon(300)},
        {"scheduled_post_id": str(row.id), "scheduled_at": _soon(400)},
    ])

    assert (body["applied"], body["refused"]) == (1, 1)
    assert body["results"][1]["error"]["code"] == "invalid_argument"


async def test_a_batch_is_one_account_and_another_accounts_item_is_refused(
    db, fake_redis, solo
):
    """Never two accounts in one answer. The batch's
    account is its first item that PASSED: a refused item does not set it, and
    a later item on another account is refused alone."""

    user, connection, _grant = solo
    other = make_x_connection(db, user, platform_user_id="2", platform_username="beta")
    gone = _queued(db, user, other, when=_at(100), content="gone", status="published")
    first = _queued(db, user, connection, when=_at(120), content="first")
    elsewhere = _queued(db, user, other, when=_at(140), content="elsewhere")
    second = _queued(db, user, connection, when=_at(160), content="second")
    stays = elsewhere.scheduled_at

    body = await _move([
        {"scheduled_post_id": str(row.id), "scheduled_at": _soon(300 + 20 * i)}
        for i, row in enumerate((gone, first, elsewhere, second))
    ])

    assert [line["ok"] for line in body["results"]] == [False, True, False, True]
    assert body["results"][0]["error"]["code"] == "conflict"
    refused = body["results"][2]["error"]
    assert refused["code"] == "invalid_argument"
    assert (refused["handle"], refused["batch_handle"]) == ("beta", "me")
    assert "beta" not in refused["message"]
    db.expire_all()
    assert db.get(ScheduledPost, elsewhere.id).scheduled_at == stays


async def test_the_pace_excludes_this_delivery_but_not_the_others(
    db, fake_redis, solo, real_mcp_guards
):
    """A five-minute nudge is inside the 10-minute gap — of its OWN slot only."""
    user, connection, _grant = solo
    row = _queued(db, user, connection, when=_at(120), content="the one moving")
    neighbour = _queued(db, user, connection, when=_at(400), content="the neighbour")

    near_self = await _move(
        [{"scheduled_post_id": str(row.id), "scheduled_at": _at(125).isoformat()}]
    )
    assert near_self["results"][0]["ok"] is True, near_self["results"][0]

    near_neighbour = await _move(
        [{"scheduled_post_id": str(row.id), "scheduled_at": _at(403).isoformat()}]
    )

    line = near_neighbour["results"][0]
    assert line["ok"] is False
    assert line["error"]["code"] == "posting_too_often"
    moved_to = datetime.fromisoformat(line["error"]["next_allowed_at"])
    assert moved_to >= neighbour.scheduled_at.replace(tzinfo=timezone.utc) + timedelta(minutes=10)


async def test_a_delivery_that_moved_after_the_check_is_refused_untouched(
    db, fake_redis, solo
):
    """The write re-reads the row under its lock: a calendar drag landing
    between the batch's check and its write is never overwritten."""
    from collections import defaultdict

    from app.mcp import reschedule_ops
    from app.mcp.auth import resolve_caller
    from app.mcp.errors import McpFailure

    user, connection, _grant = solo
    row = _queued(db, user, connection, when=_at(120))
    caller = resolve_caller()
    entry = reschedule_ops.check(
        db, caller, user, {"scheduled_post_id": row.id, "scheduled_at": _at(300)},
        defaultdict(list), set(), {},
    )
    db.rollback()
    elsewhere = _at(200)
    db.get(ScheduledPost, row.id).scheduled_at = elsewhere
    db.commit()

    with pytest.raises(McpFailure) as raised:
        reschedule_ops.apply(db, caller, user, entry)

    assert raised.value.code == "delivery_changed"
    db.expire_all()
    assert db.get(ScheduledPost, row.id).scheduled_at.replace(tzinfo=timezone.utc) == elsewhere


async def test_an_ai_app_still_cannot_move_a_delivery_past_30_days(db, fake_redis, solo):
    """Lifts the far bound for Postory's own chat only: an AI app keeps it."""
    user, connection, _grant = solo
    row = _queued(db, user, connection, when=_at(120))

    applied = await _move(
        [{"scheduled_post_id": str(row.id), "scheduled_at": _at(60 * 24 * 45).isoformat()}]
    )

    assert (applied["applied"], applied["refused"]) == (0, 1)
    assert "within 30 days" in applied["results"][0]["error"]["message"]
    db.expire_all()
    assert db.get(ScheduledPost, row.id).scheduled_at.replace(tzinfo=timezone.utc) < _at(200)


def test_only_an_in_app_caller_skips_the_far_bound():
    from app.services.publish import far_bound, mcp_time
    from app.services.studio_actions import StudioPrincipal

    class AiApp:  # McpCaller and the API key's caller carry no ``in_app``
        pass

    far = _at(60 * 24 * 45)
    assert far_bound(AiApp()) is True
    with pytest.raises(ValueError, match="within 30 days"):
        mcp_time(far, far=far_bound(AiApp()))
    assert far_bound(StudioPrincipal(user_id=None)) is False
    mcp_time(far, far=far_bound(StudioPrincipal(user_id=None)))
    with pytest.raises(ValueError, match="2 hours in the past"):
        mcp_time(_at(-121), far=False)
    assert mcp_time(_at(-119), far=False) > _at(1)
    # Unbounded is still inside the date range every read can show.
    with pytest.raises(ValueError, match="outside the supported date range"):
        mcp_time(datetime(9999, 12, 31, 23, tzinfo=timezone.utc), far=False)


async def test_browser_approval_does_not_hold_a_retime(db, fake_redis, solo):
    """The setting governs publishing now only."""
    from app.mcp import confirm_store

    user, connection, _grant = solo
    user.mcp_require_browser_approval = True
    db.commit()
    row = _queued(db, user, connection, when=_at(120))
    target = _at(300)

    body = await _move([{"scheduled_post_id": str(row.id), "scheduled_at": target.isoformat()}])

    assert body["applied"] == 1
    assert confirm_store.pending_proposal_ids(user.id) == []
    db.expire_all()
    assert db.get(ScheduledPost, row.id).scheduled_at.replace(tzinfo=timezone.utc) == target


async def test_a_tiktok_delivery_moves_in_place(db, fake_redis, solo):
    """No confirmation of its own for the new time (until 2026-12-25 it had one)."""
    user, _connection, _grant = solo
    tiktok = make_connection(db, user, platform="tiktok", platform_user_id="tt-1",
                             granted_scopes="video.publish video.upload")
    video = {"media_type": "video", "mime_type": "video/mp4", "duration_seconds": 10}
    post = make_post(db, user, content="clip", status="scheduled", social_connection_id=tiktok.id,
                     per_connection_settings={str(tiktok.id): {"privacy_level": "SELF_ONLY"}})
    make_post_media(db, post, **video)
    was = _at(120)
    row = make_scheduled_post(db, user, post, tiktok, scheduled_at=was)
    db.commit()

    target = _at(300)
    out = await _move([{"scheduled_post_id": str(row.id), "scheduled_at": target.isoformat()}])

    assert (out["applied"], out["refused"]) == (1, 0), out
    db.expire_all()
    assert db.get(ScheduledPost, row.id).scheduled_at.replace(tzinfo=timezone.utc) == target


# --------------------------------------------------------------------------- #
# a batch is paced as one set
# --------------------------------------------------------------------------- #
#: Whole minutes, so an exact hour's shift lands exactly on the next post.
_BASE = _at(60 * 24).replace(second=0, microsecond=0)
_HOUR = timedelta(hours=1)


def _series(db, user, connection, *offsets, **kw):
    return [
        _queued(db, user, connection, when=_BASE + offset, content=f"series {i}", **kw)
        for i, offset in enumerate(offsets)
    ]


async def _move_to(rows, times):
    return await _move([
        {"scheduled_post_id": str(row.id), "scheduled_at": at.isoformat()}
        for row, at in zip(rows, times)
    ])


def _times(db, ids):
    db.expire_all()
    return [db.get(ScheduledPost, i).scheduled_at.replace(tzinfo=timezone.utc) for i in ids]


@pytest.mark.parametrize(
    ("offsets", "shift"),
    [((0, 1, 2), 1), ((0, 1, 2), -1), ((0, 24, 48, 72), 24)],
    ids=["an-hour-later", "an-hour-earlier", "a-daily-series-by-a-day"],
)
async def test_a_batch_shift_moves_every_post(
    db, fake_redis, solo, real_mcp_guards, offsets, shift
):
    user, connection, _grant = solo
    rows = _series(db, user, connection, *(_HOUR * offset for offset in offsets))
    ids = [row.id for row in rows]
    later = [_BASE + _HOUR * (offset + shift) for offset in offsets]

    body = await _move_to(rows, later)

    assert (body["applied"], body["refused"]) == (len(rows), 0), body["results"]
    assert _times(db, ids) == later
    assert datetime.fromisoformat(body["results"][0]["previous_scheduled_at"]) == _BASE


async def test_a_batch_swaps_two_posts(db, fake_redis, solo, real_mcp_guards):
    user, connection, _grant = solo
    rows = _series(db, user, connection, _HOUR * 0, _HOUR)
    ids = [row.id for row in rows]

    body = await _move_to(rows, [_BASE + _HOUR, _BASE])

    assert body["applied"] == 2, body["results"]
    assert _times(db, ids) == [_BASE + _HOUR, _BASE]


async def test_a_post_that_stays_holds_its_place_against_the_batch(
    db, fake_redis, solo, real_mcp_guards
):
    """The last of three is refused by a post outside the batch, so it stays, and
    the two that would have landed on the row before them stay as well."""
    user, connection, _grant = solo
    rows = _series(db, user, connection, _HOUR * 0, _HOUR, _HOUR * 2)
    _queued(db, user, connection, when=_BASE + _HOUR * 3, content="outside")
    free = _queued(db, user, connection, when=_BASE + _HOUR * 6, content="free to go")
    ids = [row.id for row in (*rows, free)]

    body = await _move_to(
        [*rows, free], [_BASE + _HOUR, _BASE + _HOUR * 2, _BASE + _HOUR * 3, _BASE + _HOUR * 7]
    )

    assert [line["ok"] for line in body["results"]] == [False, False, False, True]
    assert {line["error"]["code"] for line in body["results"][:3]} == {"posting_too_often"}
    assert _times(db, ids) == [_BASE, _BASE + _HOUR, _BASE + _HOUR * 2, _BASE + _HOUR * 7]


async def test_two_moves_inside_the_gap_refuse_the_second(db, fake_redis, solo, real_mcp_guards):
    user, connection, _grant = solo
    rows = _series(db, user, connection, _HOUR * 0, _HOUR)
    ids = [row.id for row in rows]
    first = _BASE + _HOUR * 5

    body = await _move_to(rows, [first, first + timedelta(minutes=5)])

    assert [line["ok"] for line in body["results"]] == [True, False]
    assert body["results"][1]["error"]["code"] == "posting_too_often"
    assert _times(db, ids) == [first, _BASE + _HOUR]


async def test_the_daily_cap_holds_across_a_batch(
    db, fake_redis, solo, real_mcp_guards, monkeypatch
):
    from app.config import settings

    monkeypatch.setattr(settings, "mcp_account_daily_cap", 3)
    user, connection, _grant = solo
    rows = _series(db, user, connection, _HOUR * 0, _HOUR)
    ids = [row.id for row in rows]
    day = _BASE + timedelta(days=5)
    for i in range(2):
        _queued(db, user, connection, when=day + _HOUR * i, content=f"that day {i}")

    body = await _move_to(rows, [day + _HOUR * 2, day + _HOUR * 3])

    assert [line["ok"] for line in body["results"]] == [True, False]
    assert body["results"][1]["error"]["code"] == "daily_post_limit"
    assert _times(db, ids) == [day + _HOUR * 2, _BASE + _HOUR]


async def test_a_batch_of_replies_shifts_on_the_reply_floor(
    db, fake_redis, solo, real_mcp_guards
):
    from app.mcp import reschedule_ops
    from app.mcp.auth import resolve_caller

    user, connection, _grant = solo
    minute = timedelta(minutes=1)
    rows = _series(db, user, connection, minute * 0, minute, minute * 2)
    for row in rows:
        row.post.reply_to_platform_post_id = "1750000000000000000"
    db.commit()
    moves = [reschedule_ops._Move(row, connection, _BASE + minute * (i + 1), [f"series {i}"])
             for i, row in enumerate(rows)]

    assert reschedule_ops._settle_pace(db, resolve_caller(), moves) == {}

    moves[2].at = moves[1].at + timedelta(seconds=30)
    refused = reschedule_ops._settle_pace(db, resolve_caller(), moves)
    assert {exc.code for exc in refused.values()} == {"replying_too_often"}
    # The third stays at its old time, so the second (moving there) stays too, and the first.
    assert set(refused) == set(moves)


async def test_a_row_changed_after_the_check_keeps_its_place_in_the_batch(
    db, fake_redis, solo, real_mcp_guards
):
    """Its siblings are settled again around the time it has now: nothing lands on it."""
    from app.mcp import reschedule_ops
    from app.mcp.auth import resolve_caller

    user, connection, _grant = solo
    rows = _series(db, user, connection, _HOUR * 0, _HOUR, _HOUR * 5)
    ids = [row.id for row in rows]
    caller = resolve_caller()
    entries = reschedule_ops.check_batch(db, caller, user, [
        {"scheduled_post_id": row_id, "scheduled_at": at}
        for row_id, at in zip(ids, (_BASE + _HOUR, _BASE + _HOUR * 2, _BASE + _HOUR * 6))
    ])
    assert all(isinstance(entry, dict) for entry in entries)
    db.rollback()
    db.get(ScheduledPost, ids[1]).scheduled_at = _BASE + _HOUR + timedelta(minutes=5)
    db.commit()

    first, second, third = reschedule_ops.apply_batch(db, caller, user, entries)

    assert (first.code, second.code) == ("posting_too_often", "delivery_changed")
    assert third["scheduled_at"]
    assert _times(db, ids) == [
        _BASE, _BASE + _HOUR + timedelta(minutes=5), _BASE + _HOUR * 6,
    ]


async def test_an_item_the_pace_refuses_does_not_set_the_batchs_account(
    db, fake_redis, solo, real_mcp_guards
):
    """The account is that of the first item that passes everything, the pace
    included, and another account's rows are never left out of the pace."""
    user, connection, _grant = solo
    other = make_x_connection(db, user, platform_user_id="2", platform_username="beta")
    blocked = _queued(db, user, connection, when=_BASE, content="blocked")
    _queued(db, user, connection, when=_BASE + _HOUR * 3, content="in its way")
    moves = _queued(db, user, other, when=_BASE, content="moves")
    late = _queued(db, user, connection, when=_BASE + _HOUR, content="too late")
    ids = [row.id for row in (blocked, moves, late)]

    body = await _move_to(
        [blocked, moves, late], [_BASE + _HOUR * 3, _BASE + _HOUR * 3, _BASE + _HOUR * 8]
    )

    assert [line["ok"] for line in body["results"]] == [False, True, False]
    assert body["results"][0]["error"]["code"] == "posting_too_often"
    assert body["results"][2]["error"]["batch_handle"] == "beta"
    assert _times(db, ids) == [_BASE, _BASE + _HOUR * 3, _BASE + _HOUR]
