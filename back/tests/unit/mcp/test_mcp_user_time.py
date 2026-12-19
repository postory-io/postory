"""The user's own clock in MCP answers (``mcp/user_time.py``).

A user who says "Monday 10:00" means their clock, and the model had none:
``get_me`` and ``list_accounts`` now name the ``timezone`` the web app saved
(UTC when none), and every ``scheduled_at`` an answer carries has a
``scheduled_at_local`` beside it — the same instant at the user's offset —
in ``schedule_draft``, ``bulk_deliveries``, ``cancel_scheduled``,
``list_scheduled``, ``get_publish_status``, ``get_draft`` and ``list_drafts``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.mcp.user_time import local_iso, with_local_times
from tests.factories import make_post
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._publish_support import dispatched, solo  # noqa: F401  (fixture imports)

WARSAW = "Europe/Warsaw"


def _in_warsaw(db, user) -> None:
    user.calendar_preferences = {"tz": WARSAW}
    db.flush()


def _at(days: int = 3) -> str:
    """A whole hour ``days`` ahead, UTC."""
    moment = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    return (moment + timedelta(days=days)).isoformat()


def _local(utc_iso: str) -> str:
    return datetime.fromisoformat(utc_iso).astimezone(ZoneInfo(WARSAW)).isoformat()


# --------------------------------------------------------------------------- #
# the helper
# --------------------------------------------------------------------------- #
def test_every_scheduled_at_gets_its_local_twin_right_after_it():
    body = {
        "scheduled_at": "2026-11-23T09:00:00+00:00",
        "post_id": "p",
        "results": [{"ok": True, "scheduled_at": "2026-07-01T09:00:00+00:00"}, {"scheduled_at": None}],
        "published": [{"delivered_at": "2026-11-23T09:00:00+00:00"}],
    }
    with_local_times(body, ZoneInfo(WARSAW))
    assert list(body)[:2] == ["scheduled_at", "scheduled_at_local"]
    assert body["scheduled_at_local"] == "2026-11-23T10:00:00+01:00"
    # Daylight saving is the zone's, per instant.
    assert body["results"][0]["scheduled_at_local"] == "2026-07-01T11:00:00+02:00"
    assert "scheduled_at_local" not in body["results"][1]
    assert body["published"][0]["delivered_at_local"] == "2026-11-23T10:00:00+01:00"


def test_a_value_that_is_not_an_instant_gets_no_twin():
    assert local_iso("next_slot", ZoneInfo(WARSAW)) is None
    assert local_iso(None, ZoneInfo(WARSAW)) is None


# --------------------------------------------------------------------------- #
# where the model learns the zone
# --------------------------------------------------------------------------- #
@pytest.mark.db
async def test_get_me_and_list_accounts_name_the_users_timezone(db, fake_redis, solo):
    from app.mcp.tools_accounts import get_me, list_accounts

    user, _connection, _grant = solo
    assert (await get_me())["timezone"] == "UTC"
    _in_warsaw(db, user)
    assert (await get_me())["timezone"] == WARSAW
    assert (await list_accounts())["timezone"] == WARSAW


# --------------------------------------------------------------------------- #
# the answers that carry a delivery time
# --------------------------------------------------------------------------- #
@pytest.mark.db
async def test_schedule_list_status_draft_and_cancel_carry_the_local_time(db, fake_redis, solo):
    from app.mcp.tools_drafts import get_draft, list_drafts
    from app.mcp.tools_publish import cancel_scheduled, get_publish_status, list_scheduled, schedule_draft

    user, _connection, _grant = solo
    _in_warsaw(db, user)
    post = make_post(db, user)
    when = _at()

    queued = await schedule_draft(post_id=str(post.id), scheduled_at=when)
    assert queued["scheduled_at_local"] == _local(queued["scheduled_at"])
    assert queued["scheduled_at_local"].endswith(("+01:00", "+02:00"))

    listed = await list_scheduled()
    assert listed["items"][0]["scheduled_at_local"] == queued["scheduled_at_local"]
    status = await get_publish_status(task_id=queued["scheduled_post_id"])
    assert status["scheduled_at_local"] == queued["scheduled_at_local"]
    draft = (await get_draft(post_id=str(post.id)))["draft"]
    assert draft["schedules"][0]["scheduled_at_local"] == queued["scheduled_at_local"]
    drafts = await list_drafts(status="scheduled")
    assert drafts["items"][0]["scheduled_at_local"] == queued["scheduled_at_local"]

    cancelled = await cancel_scheduled(scheduled_post_id=queued["scheduled_post_id"])
    # The slot it no longer goes out at, so a one-line reply can name it.
    assert cancelled["scheduled_at"] == queued["scheduled_at"]
    assert cancelled["scheduled_at_local"] == queued["scheduled_at_local"]


@pytest.mark.db
async def test_a_batch_schedule_carries_the_local_time_per_item(db, fake_redis, solo):
    from app.mcp.tools_bulk import bulk_deliveries

    user, _connection, _grant = solo
    _in_warsaw(db, user)
    post = make_post(db, user)

    body = await bulk_deliveries(action="schedule", items=[{"post_id": str(post.id), "scheduled_at": _at(4)}])

    [line] = body["results"]
    assert line["ok"] is True, line
    assert line["scheduled_at_local"] == _local(line["scheduled_at"])
