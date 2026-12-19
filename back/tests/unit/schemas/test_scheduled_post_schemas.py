"""Pydantic edge of the scheduling domain — ``app.schemas.scheduled_post``.

These validators are the *only* thing standing between a client payload and a row
that the 30-second auto-publisher will act on, so every one of them is load-bearing:

* ``ScheduleEntry.must_be_future`` rejects naive and past ``scheduled_at`` — a naive
  value would later be compared against the timezone-aware ``scheduled_posts.created_at``
  / ``scheduled_at`` columns and a past value would fire the publisher on the next tick.
* ``entries`` is bounded ``1..20`` — the batch size is the publish fan-out; an empty
  list is a no-op request and 21 is abuse.
* ``DeliveryPlanUpdateEntry`` *borrows* ``UpdateScheduledPostRequest.must_be_future_if_set``
  via ``.__func__``; if that wiring ever breaks a past re-time would slip through the
  atomic delivery-plan endpoint silently. U13 is the guard.
* ``must_change_something`` / ``must_contain_operations`` reject no-op edits so the
  route never opens a ``FOR UPDATE`` transaction for nothing.

Pure validation, no I/O. Covers.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.schemas.scheduled_post import (
    CreateScheduledPostsRequest,
    DeliveryPlanUpdateEntry,
    ScheduleEntry,
    UpdateDeliveryPlanRequest,
    UpdateScheduledPostRequest,
)
from tests.support.time import NOW, freeze

# A time far enough ahead that ``must_be_future`` accepts it without freezing the
# clock — used wherever the *future-ness* is incidental and only the surrounding
# constraint (batch size, mode, list length) is under test.
_FAR_FUTURE = "2099-01-01T00:00:00+00:00"


def _entry(**kw) -> dict:
    """A valid ``ScheduleEntry`` payload; override any field via kwargs."""
    return {
        "social_connection_id": str(uuid.uuid4()),
        "scheduled_at": _FAR_FUTURE,
        **kw,
    }


# ─── ScheduleEntry.must_be_future ────────────────────────────────────────────


def test_naive_datetime_is_rejected():
    """A naive ``scheduled_at`` has no zone, so it cannot be compared against the
    aware DB columns — reject it up front rather than guess a zone."""
    with pytest.raises(ValidationError, match="must include timezone info"):
        ScheduleEntry(
            social_connection_id=uuid.uuid4(),
            scheduled_at=datetime(2099, 1, 1),
        )


def test_past_aware_datetime_is_rejected():
    """One second in the past would be claimed by the very next scheduler tick."""
    with freeze():
        with pytest.raises(ValidationError, match="must be in the future"):
            ScheduleEntry(
                social_connection_id=uuid.uuid4(),
                scheduled_at=NOW - timedelta(seconds=1),
            )


def test_future_aware_datetime_round_trips_unchanged():
    """An accepted value is stored verbatim — no silent truncation or shift."""
    future = NOW + timedelta(seconds=1)
    with freeze():
        entry = ScheduleEntry(
            social_connection_id=uuid.uuid4(),
            scheduled_at=future,
        )
    assert entry.scheduled_at == future
    assert entry.scheduled_at.utcoffset() == timedelta(0)


def test_offset_string_preserves_utcoffset():
    """A ``+05:30`` offset must NOT be coerced to UTC — the stored instant and
    the user's intended local time both depend on the offset surviving."""
    with freeze():
        entry = ScheduleEntry(
            social_connection_id=uuid.uuid4(),
            scheduled_at="2026-08-01T10:00:00+05:30",
        )
    assert entry.scheduled_at.utcoffset() == timedelta(hours=5, minutes=30)


def test_z_suffix_string_is_accepted():
    """py3.12 ``fromisoformat`` handles a trailing ``Z``; it must parse as UTC."""
    with freeze():
        entry = ScheduleEntry(
            social_connection_id=uuid.uuid4(),
            scheduled_at="2026-08-01T10:00:00Z",
        )
    assert entry.scheduled_at.utcoffset() == timedelta(0)


def test_date_only_string_is_rejected():
    """A bare date parses to a naive midnight — no zone, so it is rejected."""
    with pytest.raises(ValidationError, match="must include timezone info"):
        ScheduleEntry(
            social_connection_id=uuid.uuid4(),
            scheduled_at="2026-08-01",
        )


# ─── CreateScheduledPostsRequest bounds & mode ───────────────────────────────


def test_empty_entries_is_rejected():
    """An empty batch schedules nothing — ``min_length=1`` makes it a 422, not a
    silent success."""
    with pytest.raises(ValidationError):
        CreateScheduledPostsRequest(post_id=uuid.uuid4(), entries=[])


def test_twenty_one_entries_is_rejected():
    """``max_length=20`` bounds the publish fan-out per request."""
    with pytest.raises(ValidationError) as exc:
        CreateScheduledPostsRequest(
            post_id=uuid.uuid4(),
            entries=[_entry() for _ in range(21)],
        )
    assert any(e["loc"][-1] == "entries" or "entries" in e["loc"] for e in exc.value.errors())


def test_mode_defaults_to_auto():
    """An omitted mode auto-publishes — the historical default."""
    req = CreateScheduledPostsRequest(post_id=uuid.uuid4(), entries=[_entry()])
    assert req.mode == "auto"


def test_mode_reminder_is_accepted():
    """Reminder mode is a first-class value, not auto."""
    req = CreateScheduledPostsRequest(
        post_id=uuid.uuid4(), entries=[_entry()], mode="reminder"
    )
    assert req.mode == "reminder"


def test_mode_bogus_is_rejected():
    """The mode is a closed set — an unknown value must not fall through to auto."""
    with pytest.raises(ValidationError):
        CreateScheduledPostsRequest(
            post_id=uuid.uuid4(), entries=[_entry()], mode="bogus"
        )


# ─── UpdateScheduledPostRequest.must_be_future_if_set ────────────────────────


def test_update_scheduled_at_none_is_not_rescheduling():
    """``None`` clears/omits the field — that is not a reschedule, so the
    future-check must be skipped, not raise."""
    req = UpdateScheduledPostRequest(scheduled_at=None)
    assert req.scheduled_at is None


def test_update_past_scheduled_at_is_rejected():
    """An explicit past re-time is the same footgun as on create."""
    with freeze():
        with pytest.raises(ValidationError, match="must be in the future"):
            UpdateScheduledPostRequest(scheduled_at=NOW - timedelta(seconds=1))


# ─── DeliveryPlanUpdateEntry ─────────────────────────────────────────────────


def test_delivery_update_must_change_something():
    """An update row that changes neither time nor mode is a no-op — reject it
    so the atomic plan never claims a lock for nothing."""
    with pytest.raises(ValidationError, match="An update must change scheduled_at or mode"):
        DeliveryPlanUpdateEntry(scheduled_post_id=uuid.uuid4())


def test_delivery_update_borrows_future_validator():
    """``DeliveryPlanUpdateEntry`` reuses ``must_be_future_if_set`` via ``.__func__``.
    A past ``scheduled_at`` proves that borrowed validator is actually wired — without
    it the atomic delivery-plan endpoint would accept a re-time into the past."""
    with freeze():
        with pytest.raises(ValidationError, match="must be in the future"):
            DeliveryPlanUpdateEntry(
                scheduled_post_id=uuid.uuid4(),
                scheduled_at=NOW - timedelta(seconds=1),
            )


# ─── scheduled_at past the representable range ─────────────

# 9999-12-31T23:59:59 at -14:00 is year 10000 in UTC: Postgres stored it and every
# later read of the user's scheduled list 500'd. Nothing at or past the start of year
# 9000 (UTC) is stored, so no later sum (pacing's window, a repeat's offset) overflows.
_OVERFLOWING = [
    "9999-12-31T23:59:59-14:00",
    "9999-12-30T23:00:00Z",
    "9000-01-01T00:00:00Z",
    "8999-12-31T10:00:00-14:00",
]


@pytest.mark.parametrize("value", _OVERFLOWING)
@pytest.mark.parametrize(
    "build",
    [
        lambda v: ScheduleEntry(**_entry(scheduled_at=v)),
        lambda v: UpdateScheduledPostRequest(scheduled_at=v),
        lambda v: DeliveryPlanUpdateEntry(scheduled_post_id=uuid.uuid4(), scheduled_at=v),
        lambda v: UpdateDeliveryPlanRequest(create=[_entry(scheduled_at=v)]),
    ],
    ids=["create", "update", "plan-update", "plan-create"],
)
def test_scheduled_at_outside_the_date_range_is_refused(build, value):
    with pytest.raises(ValidationError, match="scheduled_at is outside the supported date range"):
        build(value)


def test_a_time_just_before_the_far_bound_keeps_its_offset():
    entry = ScheduleEntry(**_entry(scheduled_at="8999-12-31T09:59:59-14:00"))
    assert entry.scheduled_at.utcoffset() == timedelta(hours=-14)


# ─── UpdateDeliveryPlanRequest ───────────────────────────────────────────────


def test_delivery_plan_must_contain_operations():
    """An all-empty plan changes nothing — reject before the route opens a txn."""
    with pytest.raises(ValidationError, match="does not contain any changes"):
        UpdateDeliveryPlanRequest()


@pytest.mark.parametrize(
    "field, value",
    [
        ("create", [_entry() for _ in range(21)]),
        (
            "update",
            [
                {"scheduled_post_id": str(uuid.uuid4()), "scheduled_at": _FAR_FUTURE}
                for _ in range(21)
            ],
        ),
        ("remove_ids", [str(uuid.uuid4()) for _ in range(21)]),
    ],
)
def test_delivery_plan_lists_capped_at_twenty(field, value):
    """Every operation list is capped at 20 — each bounds a different slice of
    the same publish fan-out, so all three must enforce it."""
    with pytest.raises(ValidationError):
        UpdateDeliveryPlanRequest(**{field: value})
