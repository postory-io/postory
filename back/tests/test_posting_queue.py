"""Posting slots and the queue (``services/publish/queue.py``).

* N posts placed in one go land in N consecutive free slots;
* a slot taken by a delivery within the minimum gap is skipped;
* the daily cap is respected (a slot inside a full 24 hours is skipped);
* an account with no saved slots uses two spaced best hours, else 09/17;
* MCP ``schedule_draft(scheduled_at="next_slot")`` answers the chosen time, and
  ``bulk_deliveries`` puts each item in the next slot after the batch's earlier ones;
* the web: ``when: "next_slot"`` on create and on the delivery plan, and an explicit
  time that breaks the pace is queued with a ``pace_warnings`` entry, not refused;
* ``GET/PUT /api/accounts/{id}/slots``.

Reminder rows on the web keep these tests off the live token check and the credit
gate; the pace counts them the same as auto rows.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.models.connection_publish_prefs import ConnectionPublishPrefs
from app.models.scheduled_post import ScheduledPost
from app.services.publish import pacing, queue
from tests.factories import make_post, make_scheduled_post, make_user, make_x_connection
from tests.factories.users import auth_headers
from tests.support.fakes.redis import fake_redis  # noqa: F401, F811  (fixture import)
from tests.unit.mcp._publish_support import solo  # noqa: F401, F811  (fixture import)

pytestmark = pytest.mark.db

H = timedelta(hours=1)


def _monday(weeks: int = 1) -> datetime:
    """A Monday 00:00 UTC ``weeks`` ahead (the user's calendar is UTC)."""
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return today + timedelta(days=7 * weeks - today.weekday())


def _save_slots(db, user, conn, times=("10:00", "16:00")):
    db.add(ConnectionPublishPrefs(
        connection_id=conn.id, user_id=user.id,
        slots=[s.as_dict() for s in queue.every_day(times)],
    ))
    db.flush()


@pytest.fixture()
def account(db):
    user = make_user(db)
    conn = make_x_connection(db, user, platform_username="me")
    _save_slots(db, user, conn)
    return user, conn


def _row(db, user, conn, at):
    return make_scheduled_post(db, user, make_post(db, user), conn, scheduled_at=at)


# --------------------------------------------------------------------------- #
# the queue
# --------------------------------------------------------------------------- #
def test_four_posts_land_in_four_consecutive_free_slots(db, account):
    _user, conn = account
    monday = _monday()
    got = queue.next_slots(db, conn, 4, now=monday - 2 * H)
    assert got == [monday + 10 * H, monday + 16 * H, monday + 34 * H, monday + 40 * H]


def test_a_taken_slot_is_skipped(db, account):
    user, conn = account
    monday = _monday()
    _row(db, user, conn, monday + 10 * H + timedelta(minutes=5))  # inside the 10-min gap
    _row(db, user, conn, monday + 13 * H)  # between slots: takes none
    assert queue.next_slot(db, conn, now=monday - 2 * H) == monday + 16 * H
    # A batch's own earlier item counts too.
    assert queue.next_slot(
        db, conn, now=monday - 2 * H, taken=[monday + 16 * H]
    ) == monday + 34 * H


def test_the_daily_cap_is_respected(db, account, monkeypatch):
    from app.config import settings

    user, conn = account
    monday = _monday()
    monkeypatch.setattr(settings, "mcp_account_daily_cap", 1)
    _row(db, user, conn, monday + 9 * H)
    # Mon 10:00 and 16:00 fall inside the 24 hours after Mon 09:00.
    assert queue.next_slot(db, conn, now=monday - 2 * H) == monday + 34 * H
    for at in queue.next_slots(db, conn, 3, now=monday - 2 * H):
        pacing.check_account_pace(db, conn, at)  # every slot is pace-clean


def test_free_between_judges_each_slot_by_the_pace_and_takes_none(db, account, monkeypatch):
    """The calendar's Day: every slot a post could take now, the gap and the
    daily cap counted, none taken (Codex E)."""
    from app.config import settings

    user, conn = account
    monday = _monday()
    now = monday - 2 * H
    # Nothing booked: both of Monday's slots, and nothing past the window.
    assert queue.free_between(db, conn, monday, monday + 24 * H, now=now) == [monday + 10 * H, monday + 16 * H]
    # A delivery 5 min after 10:00 sits in its gap: 10:00 is not free, 16:00 is.
    _row(db, user, conn, monday + 10 * H + timedelta(minutes=5))
    assert queue.free_between(db, conn, monday, monday + 24 * H, now=now) == [monday + 16 * H]
    # A daily cap of 1: that delivery fills the 24 hours, so 16:00 is taken too.
    monkeypatch.setattr(settings, "mcp_account_daily_cap", 1)
    assert queue.free_between(db, conn, monday, monday + 24 * H, now=now) == []


def test_slots_route_answers_the_free_window(db, client, account):
    user, conn = account
    monday = _monday()
    url = f"/api/accounts/{conn.id}/slots"
    body = client.get(
        url,
        params={"free_from": monday.isoformat(), "free_to": (monday + 24 * H).isoformat()},
        headers=auth_headers(user),
    ).json()
    assert [datetime.fromisoformat(f.replace("Z", "+00:00")) for f in body["free"]] == [monday + 10 * H, monday + 16 * H]
    # No window: no free list. Half a window, or one too wide, is refused.
    assert client.get(url, headers=auth_headers(user)).json()["free"] == []
    assert client.get(url, params={"free_from": monday.isoformat()}, headers=auth_headers(user)).status_code == 422
    wide = {"free_from": monday.isoformat(), "free_to": (monday + 96 * H).isoformat()}
    assert client.get(url, params=wide, headers=auth_headers(user)).status_code == 422


def test_empty_slots_use_the_best_hours_else_the_fallback(db, monkeypatch):
    user = make_user(db)
    conn = make_x_connection(db, user)
    monkeypatch.setattr(
        "app.services.x_data.performance.hour_scores",
        lambda *a, **k: {7: 5.0, 21: 3.0, 12: 1.0, 15: 0.5, 3: 0.0},
    )
    found = queue.account_slots(db, conn)
    assert found.source == queue.SOURCE_BEST_HOURS
    # Two a day, spaced: 07:00, then the best hour 4+ hours from it (21:00, not 12:00's lower score).
    assert found.slots == queue.every_day(["07:00", "21:00"])
    monday = _monday()
    assert queue.next_slot(db, conn, now=monday - 2 * H) == monday + 7 * H

    monkeypatch.setattr("app.services.x_data.performance.hour_scores", lambda *a, **k: {})
    found = queue.account_slots(db, conn)
    assert found.source == queue.SOURCE_DEFAULT
    assert found.slots == queue.every_day(["09:00", "17:00"])


def test_default_best_hours_are_spaced_never_back_to_back():
    # 08:00 and 09:00 score best: the partner is the best hour 4+ hours away (15:00).
    assert queue.spaced_hours([8, 9, 10, 15, 3]) == [8, 15]
    # No scored hour that far: the fallback hour farthest from the top one.
    assert queue.spaced_hours([8, 9, 10]) == [8, 17]
    assert queue.spaced_hours([17, 18]) == [9, 17]
    # Across midnight counts on the clock: 23:00 and 01:00 are 2 hours apart.
    assert queue.spaced_hours([23, 1, 5]) == [5, 23]
    assert queue.spaced_hours([12]) == [12, 17]


def test_slots_are_read_in_the_calendar_timezone(db, account):
    user, conn = account
    user.calendar_preferences = {"tz": "Europe/Kyiv"}
    db.flush()
    monday = _monday()
    first = queue.next_slot(db, conn, now=monday - 4 * H)
    local = first.astimezone(queue.account_slots(db, conn).zone)
    assert (local.weekday(), local.hour, local.minute) == (0, 10, 0)


def test_parse_slots_validates_and_dedupes():
    assert queue.parse_slots([{"weekday": 1, "time": "09:30"}] * 2) == [queue.Slot(1, "09:30")]
    for bad in ({"weekday": 7, "time": "09:00"}, {"weekday": 0, "time": "24:00"}):
        with pytest.raises(queue.SlotsInvalid):
            queue.parse_slots([bad])


# --------------------------------------------------------------------------- #
# MCP
# --------------------------------------------------------------------------- #
async def test_mcp_schedule_draft_next_slot_answers_the_time(db, fake_redis, solo):
    from app.mcp.tools_publish import schedule_draft

    user, conn, _grant = solo
    _save_slots(db, user, conn)
    expected = queue.next_slot(db, conn)

    body = await schedule_draft(post_id=str(make_post(db, user).id), scheduled_at="next_slot")

    assert body["already_scheduled"] is False
    assert datetime.fromisoformat(body["scheduled_at"]) == expected
    assert "next free posting slot" in body["note"]
    db.expire_all()
    assert db.query(ScheduledPost).one().scheduled_at == expected


async def test_mcp_bulk_next_slot_fills_consecutive_slots(db, fake_redis, solo):
    from app.mcp.tools_bulk import bulk_deliveries

    user, conn, _grant = solo
    _save_slots(db, user, conn)
    expected = queue.next_slots(db, conn, 3)
    posts = [make_post(db, user, content=f"post {i}") for i in range(3)]

    body = await bulk_deliveries(
        action="schedule",
        items=[{"post_id": str(p.id), "scheduled_at": "next_slot"} for p in posts],
    )

    assert body["applied"] == 3, body
    got = [datetime.fromisoformat(line["scheduled_at"]) for line in body["results"]]
    assert got == expected


# --------------------------------------------------------------------------- #
# the web
# --------------------------------------------------------------------------- #
def _create(client, user, post, entry):
    return client.post(
        "/api/v1/scheduled-posts/",
        json={"post_id": str(post.id), "mode": "reminder", "entries": [entry]},
        headers=auth_headers(user),
    )


def test_web_explicit_time_breaking_the_pace_is_a_warning(db, client, account):
    user, conn = account
    at = _monday(2) + 10 * H
    _row(db, user, conn, at)
    post = make_post(db, user, content="a different post")

    res = _create(client, user, post, {
        "social_connection_id": str(conn.id),
        "scheduled_at": (at + timedelta(minutes=3)).isoformat(),
    })

    assert res.status_code == 201, res.text
    body = res.json()
    assert len(body["scheduled_posts"]) == 1
    [warning] = body["pace_warnings"]
    assert warning["code"] == "posting_too_often"
    assert warning["social_connection_id"] == str(conn.id)
    assert datetime.fromisoformat(warning["next_allowed_at"]) == at + pacing.min_gap()


def test_web_next_slot_create_and_plan(db, client, account):
    user, conn = account
    first, second = queue.next_slots(db, conn, 2)

    res = _create(client, user, make_post(db, user), {
        "social_connection_id": str(conn.id), "when": "next_slot",
    })
    assert res.status_code == 201, res.text
    assert datetime.fromisoformat(res.json()["scheduled_posts"][0]["scheduled_at"]) == first
    assert res.json()["pace_warnings"] == []

    post = make_post(db, user)
    res = client.put(
        f"/api/v1/scheduled-posts/plans/{post.id}",
        json={"create": [{"social_connection_id": str(conn.id), "when": "next_slot",
                          "mode": "reminder"}]},
        headers=auth_headers(user),
    )
    assert res.status_code == 200, res.text
    assert datetime.fromisoformat(res.json()["scheduled_posts"][0]["scheduled_at"]) == second


def test_web_entry_needs_a_time_or_next_slot(db, client, account):
    user, conn = account
    res = _create(client, user, make_post(db, user), {"social_connection_id": str(conn.id)})
    assert res.status_code == 422


# --------------------------------------------------------------------------- #
# GET/PUT /api/accounts/{id}/slots
# --------------------------------------------------------------------------- #
def test_slots_route_reads_saves_and_resets(db, client, monkeypatch):
    monkeypatch.setattr("app.services.x_data.performance.hour_scores", lambda *a, **k: {})
    user = make_user(db)
    conn = make_x_connection(db, user)
    url = f"/api/accounts/{conn.id}/slots"

    body = client.get(url, headers=auth_headers(user)).json()
    assert body["source"] == "default" and len(body["slots"]) == 14
    assert len(body["upcoming"]) == 3

    res = client.put(url, json={"slots": [
        {"weekday": 2, "time": "08:15"}, {"weekday": 2, "time": "08:15"},
        {"weekday": 0, "time": "20:00"},
    ]}, headers=auth_headers(user))
    assert res.status_code == 200, res.text
    assert res.json()["source"] == "user"
    assert res.json()["slots"] == [{"weekday": 0, "time": "20:00"}, {"weekday": 2, "time": "08:15"}]

    bad = client.put(url, json={"slots": [{"weekday": 9, "time": "08:15"}]},
                     headers=auth_headers(user))
    assert bad.status_code == 422

    reset = client.put(url, json={"slots": []}, headers=auth_headers(user)).json()
    assert reset["source"] == "default"

    other = make_user(db)
    assert client.get(url, headers=auth_headers(other)).status_code == 404


# --------------------------------------------------------------------------- #
# Codex review fixes (R005, P1-004)
# --------------------------------------------------------------------------- #
async def test_mcp_bulk_next_slot_is_decided_again_when_it_is_queued(db, fake_redis, solo, monkeypatch):
    """A concurrent call queues the slot this batch found, between its check and
    its write: the item takes the next free slot instead of the taken one."""
    from app.mcp import bulk_delivery_ops
    from app.mcp.tools_bulk import bulk_deliveries

    user, conn, _grant = solo
    _save_slots(db, user, conn)
    first, second = queue.next_slots(db, conn, 2)
    real = bulk_delivery_ops.require_batch_credits

    def another_call_takes_the_slot(db_, user_, prices):
        real(db_, user_, prices)
        _row(db_, user_, conn, first)
        db_.commit()

    monkeypatch.setattr(bulk_delivery_ops, "require_batch_credits", another_call_takes_the_slot)
    post = make_post(db, user, content="the batch's post")

    body = await bulk_deliveries(
        action="schedule", items=[{"post_id": str(post.id), "scheduled_at": "next_slot"}],
    )

    assert body["applied"] == 1, body
    assert datetime.fromisoformat(body["results"][0]["scheduled_at"]) == second


def test_spread_counts_a_draft_whose_extra_target_is_the_account(db, account):
    """A draft on another account that also targets this one (a Studio or MCP
    draft's ``target`` marker) holds this account's day and its two hours."""
    from app.services.publish.slot_spread import spread
    from tests.factories import make_bluesky_connection

    user, x = account
    bsky = make_bluesky_connection(db, user)
    _save_slots(db, user, bsky)
    monday = _monday()
    make_post(
        db, user, social_connection_id=x.id, status="draft", event_date=monday + 9 * H,
        per_connection_settings={str(bsky.id): {"target": True}},
    )
    db.commit()

    assert spread(db, [bsky], 1, now=monday - 2 * H) == [monday + 34 * H]
