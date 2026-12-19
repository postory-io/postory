"""The per-X-account REPLY pace (``services/publish/reply_pacing.py``).

Replies got their own lane: a reply neither spends the post
budget in ``pacing.py`` nor is refused by it. This file pins the lane's own two
rules and the two mechanics that make them true in a batch. Where the lanes
part — and the one rule they still share — is pinned next door, in
``test_pacing.py``.

* **the gap** refuses at 59 seconds and allows at 60, on either side of a
  reply, as ``replying_too_often``;
* **the rolling 24 hours** allows the 50th reply and refuses the 51st, as
  ``reply_daily_limit``. That is the property that used to live in
  ``tests/test_reply_target_rules.py`` as a ten-a-day cap inside the
  reply-target gate: the gate now holds identity and state rules only, and the
  number we set for the lane is 50;
* **``next_allowed_at`` on BOTH refusals** — for a reply the remedy is *wait*,
  never reschedule, so a refusal that named no slot would leave an agent with
  nothing to do. Asserted inside each rule's own case rather than in a third
  one that would pay for the same fixtures twice;
* **the in-batch accumulator** — item 3 of one call is refused by items 1 and 2
  of the same call. Without it a ten-item batch paces itself only against the
  database and stamps every row at the same instant.

The lane has **two** entry points and they answer different questions.
``check_reply_pace``, above, searches FORWARD for the earliest free slot — a
preflight's question. ``reply_send_floor`` looks BACKWARD from ``at`` — the
send-time gate's question, "may this go out now" — and the last section pins
that difference, because the gate shipped calling the forward one
and every batch of two or more replies then deferred itself forever.

The numbers come from ``reply_min_gap()`` / ``reply_daily_cap()`` — the
settings — with one case pinning what those settings currently are, so a
changed rule reds the behaviour rather than a copied literal.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.services.publish import pacing, reply_pacing
from tests.factories import (
    make_post,
    make_scheduled_post,
    make_user,
    make_x_connection,
)

pytestmark = pytest.mark.db

#: Far from "now" so no row is accidentally due, and whole minutes so the
#: 60-second edges are exact.
T = (datetime.now(timezone.utc) + timedelta(days=3)).replace(second=0, microsecond=0)
MIN = timedelta(minutes=1)
SEC = timedelta(seconds=1)
#: Any X status id will do — what puts a delivery on this lane is that the post
#: carries a reply target at all, not which one.
PARENT = "1750000000000000000"


@pytest.fixture()
def account(db):
    user = make_user(db)
    return user, make_x_connection(db, user, platform_username="me")


def _reply_row(db, user, conn, at, *, status="pending", text=None, **kw):
    """One reply delivery on the account, at ``at``."""
    post = make_post(
        db,
        user,
        content=text or f"reply {uuid4()}",
        reply_to_platform_post_id=PARENT,
    )
    return make_scheduled_post(db, user, post, conn, scheduled_at=at, status=status, **kw)


def _refused(db, conn, at, **kw) -> pacing.PaceRefused:
    with pytest.raises(pacing.PaceRefused) as raised:
        reply_pacing.check_reply_pace(db, conn, at, **kw)
    return raised.value


def test_the_lanes_two_numbers_are_the_configured_ones(db):
    """60 seconds and 50 a day, read live from settings.

    The rest of this file derives from these two calls, so this is the single
    place a changed setting has to be re-decided rather than silently accepted.
    """
    assert reply_pacing.reply_min_gap() == timedelta(seconds=60)
    assert reply_pacing.reply_daily_cap() == 50
    # The batch cadence is the floor, one number in one unit — not a second
    # literal that could drift away from it.
    assert reply_pacing.REPLY_SPACING == reply_pacing.reply_min_gap()


def test_the_gap_refuses_at_59_seconds_and_allows_at_60_on_both_sides(db, account):
    """Both sides, because a reply may also be scheduled BEFORE an existing one."""
    user, conn = account
    _reply_row(db, user, conn, T)
    gap = reply_pacing.reply_min_gap()

    refused = _refused(db, conn, T + gap - SEC)
    assert refused.code == "replying_too_often"
    assert refused.next_allowed_at == T + gap
    assert "@me" in refused.message and "60 seconds" in refused.message
    assert "ban" in refused.message
    assert _refused(db, conn, T - gap + SEC).code == "replying_too_often"

    reply_pacing.check_reply_pace(db, conn, T + gap)
    reply_pacing.check_reply_pace(db, conn, T - gap)


def test_the_rolling_day_allows_the_fiftieth_reply_and_refuses_the_fifty_first(
    db, account
):
    """The cap, at the number it moved to — the relocated gate property.

    A future reply slotted between existing ones is checked against the rows on
    BOTH sides of it, which is why the candidate sits inside the group rather
    than after it.
    """
    user, conn = account
    cap = reply_pacing.reply_daily_cap()
    step = 10 * MIN
    slots = [T + step * i for i in range(cap)]
    for at in slots[:-1]:
        _reply_row(db, user, conn, at)

    # cap - 1 on the books: a reply between two of them is the cap-th.
    between = T + 5 * MIN
    assert reply_pacing.check_reply_pace(db, conn, between).posts_in_window == cap

    _reply_row(db, user, conn, slots[-1])
    refused = _refused(db, conn, between)
    assert refused.code == "reply_daily_limit"
    # Every window holding a time before T+24h also holds all `cap` rows (they
    # all start at T or later); the first window that sheds one starts after T.
    assert refused.next_allowed_at == T + pacing.DAY
    assert "@me" in refused.message and str(cap) in refused.message


def test_the_items_of_one_batch_are_paced_against_each_other(db, account):
    """``extra`` — the rows this call has not committed yet.

    A ten-item batch that only ever read the database would find it empty ten
    times and stamp every row at the same instant. Item 3 has to be refused by
    items 1 and 2, and it is the previous item's cure, not the database's, that
    ``next_allowed_at`` names.

    The last assertion is the trap ``reply_instant`` exists to close: a bare
    ``pacing.Instant`` is a POST instant, so a caller that builds its siblings
    by hand drops them straight out of the 60-second floor.
    """
    _user, conn = account
    gap = reply_pacing.reply_min_gap()
    batch = [
        reply_pacing.reply_instant(T, uuid4()),
        reply_pacing.reply_instant(T + gap, uuid4()),
    ]

    refused = _refused(db, conn, T + gap + gap / 2, extra=batch)
    assert refused.code == "replying_too_often"
    assert refused.next_allowed_at == T + 2 * gap

    reply_pacing.check_reply_pace(db, conn, T + 2 * gap, extra=batch)

    reply_pacing.check_reply_pace(
        db, conn, T + gap / 2, extra=[pacing.Instant(T, uuid4(), "")]
    )


# --------------------------------------------------------------------------- #
# the send-time floor — the same two rules, looking the other way
# --------------------------------------------------------------------------- #
def test_the_send_floor_ignores_replies_queued_for_later(db, account):
    """The 2026-09-20 treadmill, at the level it was caused.

    ``check_reply_pace`` searches FORWARD, so a reply queued for later is one of
    the instants it paces against — right for a preflight ("when may this go
    out"), fatal at send time ("may this go out now"): the answer is always the
    last queued sibling plus a gap, the gate stamps that future instant on the
    row, and the batch pushes itself outward forever. ``reply_send_floor`` ends
    its window at ``at``, so nothing queued for later is visible to it.
    """
    user, conn = account
    gap = reply_pacing.reply_min_gap()
    for n in (1, 2, 3):
        _reply_row(db, user, conn, T + n * gap)
    at = T + SEC

    assert reply_pacing.reply_send_floor(db, conn, at) is None
    # The forward search, unchanged, still answers the other question — and its
    # answer is in the future, which is exactly what must never reach the gate.
    refused = _refused(db, conn, at)
    assert refused.code == "replying_too_often"
    assert refused.next_allowed_at > at


def test_the_send_floor_holds_the_gap_and_the_cap_behind_it(db, account):
    """Both of the lane's rules still bite, measured over what already happened.

    The gap against the most recent reply, and the rolling-24-hour cap whose
    cure is the oldest counted reply rolling off. Nothing else: no duplicate
    scan, because at send time its remedy (change the copy) is not available.
    """
    user, conn = account
    gap = reply_pacing.reply_min_gap()
    recent = T - gap / 2
    _reply_row(db, user, conn, recent)

    assert reply_pacing.reply_send_floor(db, conn, T) == recent + gap
    assert reply_pacing.reply_send_floor(db, conn, recent + gap) is None

    # Filled to the cap, all of it behind ``recent``: the gap is satisfied at
    # ``recent + gap`` and the cap is what is left to answer.
    cap = reply_pacing.reply_daily_cap()
    oldest = T - pacing.DAY + MIN
    for i in range(cap - 1):
        _reply_row(db, user, conn, oldest + i * 10 * MIN)

    assert reply_pacing.reply_send_floor(db, conn, recent + gap) == oldest + pacing.DAY


def test_the_send_floor_excludes_the_row_that_is_being_sent(db, account):
    """Self-exclusion, the property the whole gate rests on.

    The row being published counts at its own ``scheduled_at``, already in the
    past — so without ``exclude_post_id`` a single reply on an empty account
    would defer against itself every time it ran.
    """
    user, conn = account
    row = _reply_row(db, user, conn, T - 5 * SEC, status="publishing")

    assert reply_pacing.reply_send_floor(db, conn, T, exclude_post_id=row.post_id) is None
    # …and it is a real instant for anything else asking.
    assert reply_pacing.reply_send_floor(db, conn, T) is not None
