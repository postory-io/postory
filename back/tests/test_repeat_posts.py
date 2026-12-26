"""Repeating posts (``services/posts/repeat.py``).

* a ``1d`` series makes exactly one copy over two beat ticks, at anchor + 1 day,
  on the same accounts, offsets and mode, with the origin's parts, delays,
  first comment and settings;
* an occurrence keeps the user's local hour over a clock change, and neither that nor
  a move to another zone makes a second copy of one day;
* a second tick that read the cursor before the first committed is refused by
  the unique occurrence index (concurrent ticks);
* ``repeat_until`` ends the series; clearing it or deleting the origin stops
  future copies and keeps the copies made;
* a copy that cannot be scheduled stays a draft and pauses the series;
* ``GET/PUT/DELETE /api/posts/{id}/repeat``: owner only, the X duplicate warning
  as a code, the refusals.

Reminder rows keep the spawn tests off the live token check and the credit gate.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.models.notification import Notification
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.services.posts import repeat
from tests.factories import (
    make_bluesky_connection,
    make_connection,
    make_post_media,
    make_scheduled_post,
    make_thread_post,
    make_user,
    make_x_connection,
)
from tests.factories.users import auth_headers

pytestmark = pytest.mark.db

D = timedelta(days=1)
NOW = datetime.now(timezone.utc).replace(microsecond=0)


def _url(post_id) -> str:
    return f"/api/posts/{post_id}/repeat"


def _series(db, *, at=None, interval="1d", until=None, platform="bluesky", mode="reminder"):
    """A published thread with one reminder row ``at`` (default: an hour ago)."""
    user = make_user(db)
    conn = (make_x_connection if platform == "x" else make_bluesky_connection)(db, user)
    origin = make_thread_post(
        db, user, parts=("one", "two", "three"), status="archived",
        social_connection_id=conn.id,
        per_connection_settings={str(conn.id): {"content": "own words"}},
        first_comment="link in here", first_comment_delay_seconds=120,
    )
    segs = sorted(origin.segments, key=lambda s: s.position)
    segs[0].delay_seconds = 60
    make_scheduled_post(
        db, user, origin, conn, scheduled_at=at or NOW - timedelta(hours=1),
        status="published", mode=mode,
    )
    origin.repeat_interval = interval
    origin.repeat_until = until
    db.commit()  # the service rolls back on a no-op tick; keep the arrangement
    return user, conn, origin


def _copies(db, origin_id) -> list[Post]:
    return (
        db.query(Post)
        .filter(Post.repeat_source_id == origin_id)
        .order_by(Post.repeat_occurrence_at)
        .all()
    )


def _told(db, user) -> list[Notification]:
    return db.query(Notification).filter(
        Notification.user_id == user.id, Notification.type == "repeat_paused",
    ).all()


# --------------------------------------------------------------------------- #
# occurrences
# --------------------------------------------------------------------------- #
def test_next_occurrence_counts_from_the_anchor():
    anchor = datetime(2026, 1, 31, 9, tzinfo=timezone.utc)
    assert repeat.next_occurrence(anchor, "1d", after=anchor) == anchor + D
    assert repeat.next_occurrence(anchor, "1w", after=anchor - D) == anchor + 7 * D
    assert repeat.next_occurrence(anchor, "3d", after=anchor + 10 * D) == anchor + 12 * D
    # A month is a calendar month from the anchor: no drift to the 28th.
    assert repeat.next_occurrence(anchor, "1m", after=anchor) == datetime(2026, 2, 28, 9, tzinfo=timezone.utc)
    assert repeat.next_occurrence(
        anchor, "1m", after=datetime(2026, 3, 1, tzinfo=timezone.utc)
    ) == datetime(2026, 3, 31, 9, tzinfo=timezone.utc)


def test_an_occurrence_keeps_the_local_hour_over_a_clock_change():
    from zoneinfo import ZoneInfo

    warsaw = ZoneInfo("Europe/Warsaw")  # changes and 2027-10-31

    def first(anchor, interval, after=None):
        return repeat.next_occurrence(anchor, interval, after=after or anchor, zone=warsaw)

    winter = datetime(2027, 3, 22, 8, tzinfo=timezone.utc)  # Monday 09:00 there
    assert first(winter, "1w") == datetime(2027, 3, 29, 7, tzinfo=timezone.utc)
    assert first(winter, "1d", after=datetime(2027, 3, 27, 8, tzinfo=timezone.utc)) == datetime(
        2027, 3, 28, 7, tzinfo=timezone.utc)
    summer = datetime(2027, 10, 25, 7, tzinfo=timezone.utc)
    assert first(summer, "1w") == datetime(2027, 11, 1, 8, tzinfo=timezone.utc)
    # Years on, still 09:00: nothing drifts and none is skipped by the jump to k.
    assert first(winter, "1d", after=datetime(2029, 7, 10, 6, 59, tzinfo=timezone.utc)) == datetime(
        2029, 7, 10, 7, tzinfo=timezone.utc)
    # 02:30 does not exist that night: the hour after it.
    night = datetime(2027, 3, 27, 1, 30, tzinfo=timezone.utc)
    assert first(night, "1d") == datetime(2027, 3, 28, 1, 30, tzinfo=timezone.utc)
    # A month from the 31st, across the change.
    assert first(datetime(2027, 1, 31, 8, tzinfo=timezone.utc), "1m", after=datetime(2027, 3, 1, tzinfo=timezone.utc)) == (
        datetime(2027, 3, 31, 7, tzinfo=timezone.utc))
    assert repeat.next_occurrence(datetime(9999, 12, 28, 9, tzinfo=timezone.utc), "1d", zone=warsaw,
                                  after=datetime(9999, 12, 31, 9, tzinfo=timezone.utc)) is None


def test_next_occurrence_past_year_9999_is_none():
    """A series anchored at the end of the date range has no next
    copy — not an OverflowError that 500s every read of its repeat."""
    anchor = datetime(9999, 12, 28, 9, tzinfo=timezone.utc)
    for interval in ("1d", "1w", "1m"):
        assert repeat.next_occurrence(anchor, interval, after=anchor + 3 * D) is None


def test_repeat_until_outside_the_date_range_is_refused():
    from pydantic import ValidationError

    from app.api.routes.post_repeat import SetRepeatRequest

    with pytest.raises(ValidationError, match="until is outside the supported date range"):
        SetRepeatRequest(interval="1w", until="9999-12-31T23:59:59-14:00")
    with pytest.raises(ValidationError, match="until is outside the supported date range"):
        SetRepeatRequest(interval="1w", until="9500-01-01T00:00:00")
    assert SetRepeatRequest(interval="1w", until="2099-01-01T00:00:00").until.tzinfo is None


# --------------------------------------------------------------------------- #
# spawning
# --------------------------------------------------------------------------- #
def test_a_daily_series_spawns_exactly_one_copy_over_two_ticks(db):
    user, conn, origin = _series(db)
    anchor = NOW - timedelta(hours=1)

    first = repeat.spawn_due(db, now=NOW)
    second = repeat.spawn_due(db, now=NOW + timedelta(minutes=5))

    copies = _copies(db, origin.id)
    assert len(copies) == 1 and first == [copies[0].id] and second == []
    copy = copies[0]
    assert copy.repeat_occurrence_at == anchor + D
    assert copy.created_via == "repeat" and copy.status == "scheduled"
    assert copy.event_date == anchor + D
    assert copy.content == "one"
    assert [s.content for s in sorted(copy.segments, key=lambda s: s.position)] == ["two", "three"]
    assert sorted(copy.segments, key=lambda s: s.position)[0].delay_seconds == 60
    assert copy.first_comment == "link in here" and copy.first_comment_delay_seconds == 120
    assert copy.per_connection_settings[str(conn.id)]["content"] == "own words"
    assert copy.repeat_interval is None  # a copy is not a series itself
    rows = db.query(ScheduledPost).filter(ScheduledPost.post_id == copy.id).all()
    assert [(r.social_connection_id, r.scheduled_at, r.mode, r.status, r.created_via) for r in rows] == [
        (conn.id, anchor + D, "reminder", "pending", "repeat")
    ]
    db.refresh(origin)
    assert origin.repeat_last_spawned_at == anchor + D

    # A day later the next occurrence comes into the horizon: one more copy.
    assert len(repeat.spawn_due(db, now=NOW + D)) == 1
    assert [c.repeat_occurrence_at for c in _copies(db, origin.id)] == [anchor + D, anchor + 2 * D]


def test_a_tick_with_a_stale_cursor_is_refused_by_the_occurrence_index(db):
    """Two ticks that both read the cursor before either committed: one copy."""
    _user, _conn, origin = _series(db)
    assert repeat.spawn_one(db, origin.id, now=NOW) is not None
    # The second tick's view: the cursor as it was before the first committed.
    db.query(Post).filter(Post.id == origin.id).update({"repeat_last_spawned_at": None})
    db.commit()
    assert repeat.spawn_one(db, origin.id, now=NOW) is None
    assert len(_copies(db, origin.id)) == 1


def _in_zone(db, user, name) -> None:
    user.calendar_preferences = {**(user.calendar_preferences or {}), "tz": name}
    db.commit()


def _hours(db, origin_id) -> list[datetime]:
    return [c.repeat_occurrence_at for c in _copies(db, origin_id)]


def _ticks(db, start: datetime, days: int) -> None:
    """The beat over ``days``, every 3 hours."""
    for step in range(days * 8):
        repeat.spawn_due(db, now=start + timedelta(hours=3 * step))


def test_a_series_makes_one_copy_a_day_over_both_clock_changes(db):
    for month, day, before, after in ((3, 28, 8, 7), (10, 31, 7, 8)):
        anchor = datetime(2027, month, day, before, tzinfo=timezone.utc) - 3 * D
        user, _conn, origin = _series(db, at=anchor)
        _in_zone(db, user, "Europe/Warsaw")
        _ticks(db, anchor, 5)
        assert _hours(db, origin.id) == [
            anchor + D, anchor + 2 * D,
            datetime(2027, month, day, after, tzinfo=timezone.utc),
            datetime(2027, month, day, after, tzinfo=timezone.utc) + D,
            datetime(2027, month, day, after, tzinfo=timezone.utc) + 2 * D,
        ]
        origin.repeat_interval = None
        db.commit()


def test_a_series_that_drifted_before_makes_no_second_copy_that_day(db):
    """A live series from before copies kept the local hour: its copy of the day went out at the old
    hour, an hour before the right one."""
    anchor = datetime(2027, 10, 25, 7, tzinfo=timezone.utc)  # 09:00 in Warsaw, then 08:00 after 31 October
    user, _conn, origin = _series(db, at=anchor)
    _in_zone(db, user, "Europe/Warsaw")
    origin.repeat_last_spawned_at = datetime(2027, 11, 3, 7, tzinfo=timezone.utc)
    db.commit()
    _ticks(db, datetime(2027, 11, 2, 9, tzinfo=timezone.utc), 2)
    assert _hours(db, origin.id) == [datetime(2027, 11, 4, 8, tzinfo=timezone.utc)]


@pytest.mark.parametrize("name", ["America/Anchorage", "Asia/Tokyo"])
def test_a_user_who_moves_gets_one_copy_a_day(db, name):
    """From London in summer, 9 hours west or 8 east, after London's own clock change."""
    anchor = datetime(2027, 10, 28, 8, tzinfo=timezone.utc)
    user, _conn, origin = _series(db, at=anchor)
    _in_zone(db, user, "Europe/London")
    _ticks(db, anchor, 4)
    before = _hours(db, origin.id)
    _in_zone(db, user, name)
    _ticks(db, anchor + 4 * D, 4)
    made = _hours(db, origin.id)
    assert made[: len(before)] == before and len(made) == 8
    gaps = [later - earlier for earlier, later in zip(made, made[1:])]
    assert all(timedelta(hours=22) <= gap <= timedelta(hours=26) for gap in gaps), gaps


@pytest.mark.parametrize("before, after, anchor", [
    ("1d", "1w", datetime(2027, 3, 8, 9, tzinfo=timezone.utc)),
    ("1w", "1m", datetime(2027, 2, 15, 9, tzinfo=timezone.utc)),
])
def test_a_changed_interval_still_gets_the_copy_due_tomorrow(db, before, after, anchor):
    """The latest copy went out the day before the new interval's own next one, whose day is the last one too."""
    due = datetime(2027, 3, 15, 9, tzinfo=timezone.utc)
    now = due - timedelta(hours=20)
    user, _conn, origin = _series(db, at=anchor, interval=before)
    origin.repeat_last_spawned_at = due - D
    db.commit()
    state = repeat.set_repeat(db, user, origin.id, after, due + timedelta(hours=1), now=now)
    assert state.next_occurrence_at == due
    assert repeat.spawn_one(db, origin.id, now=now) is not None
    assert _hours(db, origin.id) == [due]


def test_accounts_keep_their_offsets_and_media_is_copied(db, monkeypatch):
    copied: list[tuple[str, str]] = []
    monkeypatch.setattr("app.services.r2_storage.head_object", lambda key: None)
    monkeypatch.setattr("app.services.media_library.stored_image_size", lambda *_: None)
    monkeypatch.setattr("app.services.r2_storage.copy_object", lambda src, dst: copied.append((src, dst)))
    # Two accounts: lift the one-account plan cap, or the second is suspended.
    monkeypatch.setattr("app.services.plan_limits.connections.social_account_limit", lambda *_a, **_k: None, raising=False)
    user, conn, origin = _series(db)
    other = make_bluesky_connection(db, user)
    anchor = NOW - timedelta(hours=1)
    make_scheduled_post(
        db, user, origin, other, scheduled_at=anchor + timedelta(minutes=10),
        status="published", mode="reminder",
    )
    make_post_media(db, origin, user_id=user.id)
    db.commit()

    (copy_id,) = repeat.spawn_due(db, now=NOW)

    rows = db.query(ScheduledPost).filter(ScheduledPost.post_id == copy_id).all()
    assert sorted((r.social_connection_id, r.scheduled_at) for r in rows) == sorted([
        (conn.id, anchor + D), (other.id, anchor + D + timedelta(minutes=10)),
    ])
    assert len(copied) == 1 and "/library/" in copied[0][1]


@pytest.mark.parametrize("year, second_day, copied", [(8999, 28, False), (9999, 28, False), (8999, 12, True)])
def test_a_copy_whose_delivery_falls_past_the_date_range_is_never_made(db, monkeypatch, year, second_day, copied):
    """Weekly, deliveries on 12-10 and 12-28. The 12-17 copy's
    second delivery would land in January of the next year — past the far bound
    (8999), or past year 9999 itself (9999: an OverflowError that once crashed
    the tick after the copy and the cursor were written). No copy, no cursor
    move, and the API reads no next occurrence. With the second on 12-12 (it
    fits) the same tick copies, so nothing else stops it."""
    monkeypatch.setattr("app.services.plan_limits.connections.social_account_limit", lambda *_a, **_k: None, raising=False)
    anchor = datetime(year, 12, 10, 9, tzinfo=timezone.utc)
    user, conn, origin = _series(db, at=anchor, interval="1w")
    other = make_bluesky_connection(db, user)
    make_scheduled_post(
        db, user, origin, other, scheduled_at=anchor.replace(day=second_day),
        status="published", mode="reminder",
    )
    db.commit()
    tick = datetime(year, 12, 17, 0, tzinfo=timezone.utc)

    made = repeat.spawn_one(db, origin.id, now=tick)

    db.refresh(origin)
    if copied:
        assert made is not None and len(_copies(db, origin.id)) == 1
        return
    assert made is None and _copies(db, origin.id) == []
    assert origin.repeat_last_spawned_at is None
    assert repeat.repeat_state(db, user, origin.id, now=tick).next_occurrence_at is None


def test_repeat_until_ends_the_series(db):
    anchor = NOW - timedelta(hours=1)
    _user, _conn, origin = _series(db, until=anchor + timedelta(hours=12))
    assert repeat.spawn_due(db, now=NOW) == []
    assert _copies(db, origin.id) == []


def test_clearing_or_deleting_the_origin_stops_copies_and_keeps_the_made_ones(db, client):
    user, _conn, origin = _series(db)
    (copy_id,) = repeat.spawn_due(db, now=NOW)

    r = client.delete(_url(origin.id), headers=auth_headers(user))
    assert r.status_code == 200 and r.json()["interval"] is None
    assert repeat.spawn_due(db, now=NOW + D) == []
    assert db.get(Post, copy_id) is not None

    # A deleted origin: its copies stay, now with no series.
    user2, _c2, origin2 = _series(db)
    (copy2,) = repeat.spawn_due(db, now=NOW)
    assert client.delete(f"/api/posts/{origin2.id}", headers=auth_headers(user2)).status_code in (200, 204)
    db.expire_all()
    kept = db.get(Post, copy2)
    assert kept is not None and kept.repeat_source_id is None
    assert repeat.spawn_due(db, now=NOW + D) == []


def test_a_copy_that_cannot_be_scheduled_stays_a_draft_and_pauses_the_series(db, monkeypatch):
    from fastapi import HTTPException

    user, _conn, origin = _series(db)

    def refuse(*_a, **_k):
        raise HTTPException(status_code=409, detail="nope")

    with monkeypatch.context() as patched:
        patched.setattr("app.services.publish.schedule.schedule_post", refuse)
        (copy_id,) = repeat.spawn_due(db, now=NOW)
    assert db.get(Post, copy_id).status == "draft"
    assert db.query(ScheduledPost).filter(ScheduledPost.post_id == copy_id).count() == 0

    assert repeat.spawn_due(db, now=NOW + D) == []  # paused behind the draft
    (note,) = _told(db, user)  # once, however many ticks it waits
    assert note.data["cta"] == f"/calendar?view=list&focus={copy_id}"
    assert (note.data["reason"], note.data["i18n"]["key"]) == ("refused", "repeat_paused")
    assert "nope" not in f"{note.title} {note.body}"
    state = repeat.repeat_state(db, user, origin.id, now=NOW + D)
    assert (state.paused_by_post_id, state.next_occurrence_at) == (copy_id, None)

    db.delete(db.get(Post, copy_id))
    db.commit()
    state = repeat.repeat_state(db, user, origin.id, now=NOW + D)
    assert state.paused_by_post_id is None and state.next_occurrence_at is not None
    assert len(repeat.spawn_due(db, now=NOW + D)) == 1  # resumes once it is gone
    assert len(_told(db, user)) == 1  # a copy that is scheduled says nothing


def test_a_paused_series_goes_on_once_its_draft_is_scheduled(db, client):
    user, conn, origin = _series(db)
    copy = make_thread_post(
        db, user, parts=("one",), status="draft", social_connection_id=conn.id,
        repeat_source_id=origin.id, repeat_occurrence_at=NOW + D,
    )
    db.commit()
    headers = auth_headers(user)
    paused = client.get(_url(origin.id), headers=headers).json()
    assert (paused["paused_by_post_id"], paused["next_occurrence_at"]) == (str(copy.id), None)
    # Changing the interval does not start it again: the draft still waits.
    changed = client.put(_url(origin.id), json={"interval": "3d"}, headers=headers).json()
    assert (changed["paused_by_post_id"], changed["next_occurrence_at"]) == (str(copy.id), None)
    assert _told(db, user) == []  # a read or a change tells nobody

    make_scheduled_post(db, user, copy, conn, scheduled_at=NOW + D, status="pending", mode="reminder")
    copy.status = "scheduled"
    db.commit()
    going = client.get(_url(origin.id), headers=headers).json()
    assert going["paused_by_post_id"] is None and going["next_occurrence_at"]


def test_a_failed_pause_notice_keeps_the_copy_and_the_tick(db, monkeypatch):
    user, _conn, origin = _series(db)
    monkeypatch.setattr(repeat, "_schedule_copy", lambda *_a, **_k: "error")

    def broken(*_a, **_k):
        raise RuntimeError("no notifications today")

    monkeypatch.setattr("app.services.notifications.upsert", broken)
    (copy_id,) = repeat.spawn_due(db, now=NOW)
    assert db.get(Post, copy_id).status == "draft"
    assert _told(db, user) == []


def test_a_series_stopped_while_its_copy_failed_tells_nobody(db, monkeypatch):
    user, _conn, origin = _series(db)

    def stopped_meanwhile(db_, user_, *_a, **_k):
        repeat.clear_repeat(db_, user_, origin.id)
        return "error"

    monkeypatch.setattr(repeat, "_schedule_copy", stopped_meanwhile)
    assert len(repeat.spawn_due(db, now=NOW)) == 1
    assert _told(db, user) == []


def test_a_copy_whose_media_did_not_copy_is_never_scheduled_text_only(db, monkeypatch):
    """An R2 copy failure leaves the copy an unscheduled draft (the series
    pauses), never a text-only publish of a post with attachments."""
    def broken_copy(src, dst):
        raise RuntimeError("r2 down")

    monkeypatch.setattr("app.services.r2_storage.head_object", lambda key: None)
    monkeypatch.setattr("app.services.media_library.stored_image_size", lambda *_: None)
    monkeypatch.setattr("app.services.r2_storage.copy_object", broken_copy)
    user, _conn, origin = _series(db)
    make_post_media(db, origin, user_id=user.id)
    db.commit()

    (copy_id,) = repeat.spawn_due(db, now=NOW)
    assert db.get(Post, copy_id).status == "draft"
    assert db.query(ScheduledPost).filter(ScheduledPost.post_id == copy_id).count() == 0
    monkeypatch.undo()
    assert repeat.spawn_due(db, now=NOW + D) == []  # paused behind the draft
    (note,) = _told(db, user)
    assert (note.data["post_id"], note.data["reason"]) == (str(copy_id), "media_copy_failed")


def test_a_mixed_mode_copy_is_scheduled_all_or_nothing(db, monkeypatch):
    """One mode scheduled, the next refused — the first mode's rows are
    taken back, so the copy is a draft with no rows and the series pauses."""
    from fastapi import HTTPException

    from app.services.publish import schedule as schedule_mod

    monkeypatch.setattr("app.services.plan_limits.connections.social_account_limit", lambda *_a, **_k: None, raising=False)
    user, conn, origin = _series(db)
    other = make_bluesky_connection(db, user)
    make_scheduled_post(
        db, user, origin, other, scheduled_at=NOW - timedelta(minutes=50),
        status="published", mode="auto",
    )
    db.commit()
    real = schedule_mod.schedule_post
    modes: list[str] = []

    def auto_ok_reminder_refused(db_, user_, post, entries, *, mode, **kw):
        modes.append(mode)
        if mode == "auto":  # stands in for a passing auto schedule: real rows, committed
            return real(db_, user_, post, entries, mode="reminder", **kw)
        raise HTTPException(status_code=402, detail="nope")

    monkeypatch.setattr(schedule_mod, "schedule_post", auto_ok_reminder_refused)
    (copy_id,) = repeat.spawn_due(db, now=NOW)
    db.expire_all()
    assert modes == ["auto", "reminder"]
    assert db.get(Post, copy_id).status == "draft"
    assert db.query(ScheduledPost).filter(ScheduledPost.post_id == copy_id).count() == 0
    monkeypatch.undo()
    assert repeat.spawn_due(db, now=NOW + D) == []  # paused behind the draft


# --------------------------------------------------------------------------- #
# the route
# --------------------------------------------------------------------------- #
def test_set_read_and_warn_for_x(db, client):
    user, conn, origin = _series(db, platform="x", interval=None)
    until = (NOW + 30 * D).isoformat()
    r = client.put(_url(origin.id), json={"interval": "1w", "until": until}, headers=auth_headers(user))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["interval"] == "1w"
    assert body["warnings"] == [{"code": "x_duplicate_content", "connection_ids": [str(conn.id)]}]
    expected = (NOW - timedelta(hours=1) + 7 * D)
    assert datetime.fromisoformat(body["next_occurrence_at"]) == expected
    assert client.get(_url(origin.id), headers=auth_headers(user)).json()["interval"] == "1w"


def test_no_warning_without_x(db, client):
    user, _conn, origin = _series(db, interval=None)
    r = client.put(_url(origin.id), json={"interval": "1d"}, headers=auth_headers(user))
    assert r.status_code == 200 and r.json()["warnings"] == []


def test_an_end_before_the_first_copy_is_refused(db, client):
    user, _conn, origin = _series(db, interval=None)
    headers = auth_headers(user)
    soon = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
    r = client.put(_url(origin.id), json={"interval": "1w", "until": soon}, headers=headers)
    assert r.status_code == 400, r.text
    body = r.json()
    assert body["code"] == "repeat_until_before_first"
    assert datetime.fromisoformat(body["first_occurrence_at"]) > datetime.fromisoformat(soon)
    assert client.get(_url(origin.id), headers=headers).json()["interval"] is None
    # The same end with a step that fits before it is fine.
    assert client.put(_url(origin.id), json={"interval": "1d", "until": soon}, headers=headers).status_code == 200


def test_refusals(db, client):
    user, _conn, origin = _series(db, interval=None)
    headers = auth_headers(user)
    stranger = make_user(db)
    db.commit()
    assert client.put(_url(origin.id), json={"interval": "1d"}, headers=auth_headers(stranger)).status_code == 404
    assert client.get(_url(origin.id), headers=auth_headers(stranger)).status_code == 404
    assert client.put(_url(origin.id), json={"interval": "5d"}, headers=headers).status_code == 422
    past = (NOW - D).isoformat()
    assert client.put(_url(origin.id), json={"interval": "1d", "until": past}, headers=headers).status_code == 400

    draft = make_thread_post(db, user, parts=("a",))
    db.commit()
    assert client.put(_url(draft.id), json={"interval": "1d"}, headers=headers).status_code == 409

    assert client.put(_url(origin.id), json={"interval": "1d"}, headers=headers).status_code == 200
    (copy_id,) = repeat.spawn_due(db, now=NOW)
    r = client.put(_url(copy_id), json={"interval": "1d"}, headers=headers)
    assert r.status_code == 409
    assert client.get(_url(copy_id), headers=headers).json()["source_post_id"] == str(origin.id)


# --------------------------------------------------------------------------- #
# surfaces
# --------------------------------------------------------------------------- #
def test_an_auto_series_copy_is_queued_for_auto_publish(db, monkeypatch):
    monkeypatch.setattr("app.services.publish_credits.require_publish_credits", lambda *_a, **_k: None)
    _user, conn, origin = _series(db, mode="auto", platform="x")
    (copy_id,) = repeat.spawn_due(db, now=NOW)
    row = db.query(ScheduledPost).filter(ScheduledPost.post_id == copy_id).one()
    assert (row.social_connection_id, row.mode, row.status) == (conn.id, "auto", "pending")


def test_a_copy_keeps_the_series_labels_and_pays_no_media_fee(db, monkeypatch):
    from app.services import post_labels

    monkeypatch.setattr("app.services.r2_storage.head_object", lambda key: None)
    monkeypatch.setattr("app.services.media_library.stored_image_size", lambda *_: None)
    monkeypatch.setattr("app.services.r2_storage.copy_object", lambda src, dst: None)
    user, _conn, origin = _series(db)
    news = post_labels.create_label(db, user.id, "news")
    promo = post_labels.create_label(db, user.id, "promo")
    post_labels.set_labels(db, user.id, origin.id, [news.id, promo.id])
    make_post_media(db, origin, user_id=user.id, media_type="video", file_size=150 * 1024 * 1024)
    db.commit()

    (copy_id,) = repeat.spawn_due(db, now=NOW)

    copy = db.get(Post, copy_id)
    db.refresh(copy)
    assert sorted(lab.name for lab in post_labels.labels_of(db, [copy_id])[copy_id]) == ["news", "promo"]
    assert copy.media_fee_charged_at is None


def test_media_added_to_a_repeat_copy_is_free(db, monkeypatch):
    from app.models.post_media import PostMedia
    from app.schemas.post import UpdatePostRequest
    from app.services.posts.update import update_post

    monkeypatch.setattr("app.services.r2_storage.head_object", lambda key: None)
    monkeypatch.setattr("app.services.media_library.stored_image_size", lambda *_: None)
    monkeypatch.setattr("app.services.r2_storage.copy_object", lambda src, dst: None)
    user, _conn, origin = _series(db)
    reused = make_post_media(db, origin, user_id=user.id, media_type="video", file_size=150 * 1024 * 1024)
    db.commit()

    (copy_id,) = repeat.spawn_due(db, now=NOW)
    copy = db.get(Post, copy_id)
    db.refresh(copy)
    (copied,) = db.query(PostMedia).filter(PostMedia.post_id == copy_id).all()
    assert copied.copied_from_id == reused.id

    make_post_media(db, copy, user_id=user.id, media_type="video", file_size=150 * 1024 * 1024)
    update_post(db, user, copy.id, UpdatePostRequest(content="Edited repeat"))
    db.refresh(copy)
    assert copy.media_fee_charged_at is None


# --------------------------------------------------------------------------- #
# a network that takes no repeat (YouTube)
# --------------------------------------------------------------------------- #
def _youtube(db, user):
    return make_connection(db, user, platform="youtube", platform_username="chan", token_status="valid")


def _assert_no_repeat(response, connection):
    body = response.json()
    assert response.status_code == 422, body
    assert (body["code"], body["capability"], body["network"], body["connection_id"], body["detail"]) == (
        "capability_unsupported", "repeat", "youtube", str(connection.id), "YouTube doesn't allow repeating posts")


def test_only_youtube_and_tiktok_take_no_repeat():
    from app.services.networks.registry import PROVIDERS

    assert [p for p in PROVIDERS if not repeat.takes_repeat(p)] == ["tiktok", "youtube"]


@pytest.mark.parametrize("beside", [False, True])
@pytest.mark.parametrize("status", ["pending", "published", "failed"])
def test_a_post_with_a_youtube_delivery_cannot_repeat(db, client, beside, status):
    user, conn, origin = _series(db, interval=None)
    youtube = _youtube(db, user)
    if not beside:
        db.query(ScheduledPost).filter(ScheduledPost.post_id == origin.id).delete()
    row = make_scheduled_post(db, user, origin, youtube, scheduled_at=NOW + D, status=status)
    db.commit()
    headers = auth_headers(user)
    _assert_no_repeat(client.put(_url(origin.id), json={"interval": "1w"}, headers=headers), youtube)
    assert client.get(_url(origin.id), headers=headers).json()["interval"] is None
    # Off the post, the others repeat.
    db.delete(db.get(ScheduledPost, row.id))
    db.commit()
    if beside:
        assert client.put(_url(origin.id), json={"interval": "1w"}, headers=headers).status_code == 200


def test_a_youtube_account_joins_no_series(db, client, monkeypatch):
    monkeypatch.setattr("app.services.plan_limits.suspended_connection_ids", lambda *a, **k: set())  # a second account
    user, conn, origin = _series(db, at=NOW + D, interval="1w")
    origin.status = "scheduled"
    queued = db.query(ScheduledPost).filter(ScheduledPost.post_id == origin.id).one()
    queued.status = "pending"
    youtube = _youtube(db, user)
    db.commit()
    headers = auth_headers(user)
    entry = {"social_connection_id": str(youtube.id), "scheduled_at": (NOW + 2 * D).isoformat(), "mode": "reminder"}
    _assert_no_repeat(client.post("/api/v1/scheduled-posts/", headers=headers, json={
        "post_id": str(origin.id), "mode": "reminder", "entries": [{k: entry[k] for k in ("social_connection_id", "scheduled_at")}],
    }), youtube)
    _assert_no_repeat(client.put(f"/api/v1/scheduled-posts/plans/{origin.id}", headers=headers, json={"create": [entry]}), youtube)
    # A released row of it neither comes back.
    released = make_scheduled_post(db, user, origin, youtube, scheduled_at=NOW + 2 * D, status="cancelled", mode="reminder")
    db.commit()
    _assert_no_repeat(client.patch(f"/api/v1/scheduled-posts/{released.id}", headers=headers,
                                   json={"scheduled_at": (NOW + 3 * D).isoformat()}), youtube)
    db.expire_all()
    assert db.get(ScheduledPost, released.id).status == "cancelled"
    # Its last series stopped, the account is free again: this is the series' rule, not the account's.
    assert client.delete(_url(origin.id), headers=headers).status_code == 200
    again = client.post("/api/v1/scheduled-posts/", headers=headers, json={
        "post_id": str(origin.id), "mode": "reminder", "entries": [{k: entry[k] for k in ("social_connection_id", "scheduled_at")}]})
    assert "doesn't allow repeating" not in again.text


def test_a_youtube_row_that_got_in_a_series_is_skipped_by_its_copies(db):
    user, conn, origin = _series(db)
    youtube = _youtube(db, user)
    # Earlier than the series' own row: it moves no anchor either.
    make_scheduled_post(db, user, origin, youtube, scheduled_at=NOW - 5 * timedelta(hours=1), status="published", mode="reminder")
    db.commit()
    (copy_id,) = repeat.spawn_due(db, now=NOW)
    rows = db.query(ScheduledPost).filter(ScheduledPost.post_id == copy_id).all()
    assert [(r.social_connection_id, r.scheduled_at) for r in rows] == [(conn.id, NOW - timedelta(hours=1) + D)]


def test_a_series_of_a_youtube_account_alone_makes_no_copy(db):
    user, conn, origin = _series(db)
    youtube = _youtube(db, user)
    db.query(ScheduledPost).filter(ScheduledPost.post_id == origin.id).update(
        {ScheduledPost.social_connection_id: youtube.id})
    db.commit()
    assert repeat.spawn_due(db, now=NOW) == [] and _copies(db, origin.id) == []
