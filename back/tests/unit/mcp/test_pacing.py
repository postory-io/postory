"""The per-X-account posting pace (``services/publish/pacing.py``).

Every case is one of our three rules at its edge, or the counting
underneath them:

* **the gap** refuses at 9:59 and allows at 10:00, on either side of a post;
* **every Postory delivery counts** — a web schedule and an AI-app publish-now
  together — while cancelled, skipped and nothing-went-out rows never do, and a
  thread with parts out does;
* **the rolling 24 hours** allows the 30th post and refuses the 31st, including
  a future schedule slotted between two groups of existing ones;
* **``next_allowed_at``** is the earliest slot that passes every rule, through
  chained conflicts;
* **identical text** inside 24 hours is refused, and a delivered post's own row
  is never excused.

Since 2026-09-20 replies are a **separate lane**, so three more cases pin where
the two budgets part and where they do not: a reply does not move this 30, a
post does not move ``reply_pacing``'s 50, ``duplicate_content`` still reads
every delivery on the account whichever lane it is on, and ``Instant.is_reply``
is read from the post's reply target — NOT from ``created_via``, so a reply
drafted in the web composer is still a reply here.

The numbers come from ``pacing.min_gap()`` / ``daily_cap()`` and
``reply_pacing.reply_daily_cap()`` — the settings — so a changed rule reds the
behaviour, not a copied literal.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastmcp.exceptions import ToolError

from app.services.publish import pacing, reply_pacing
from tests.factories import (
    make_post,
    make_publish_task,
    make_scheduled_post,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._publish_support import _error, solo  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

#: Far from "now" so no row is accidentally due, and whole minutes so the
#: edges are exact.
T = (datetime.now(timezone.utc) + timedelta(days=3)).replace(second=0, microsecond=0)
MIN = timedelta(minutes=1)
#: Any X status id will do — what puts a delivery on the reply lane is that the
#: post carries one at all.
PARENT = "1750000000000000000"


@pytest.fixture()
def account(db):
    user = make_user(db)
    return user, make_x_connection(db, user, platform_username="me")


def _row(db, user, conn, at, *, status="pending", text=None, **kw):
    post = make_post(db, user, content=text or f"post {uuid4()}")
    return make_scheduled_post(db, user, post, conn, scheduled_at=at, status=status, **kw)


def _reply_row(db, user, conn, at, *, status="pending", text=None, **kw):
    """The same delivery on the REPLY lane: its post carries a reply target."""
    post = make_post(
        db,
        user,
        content=text or f"reply {uuid4()}",
        reply_to_platform_post_id=PARENT,
    )
    return make_scheduled_post(db, user, post, conn, scheduled_at=at, status=status, **kw)


def _refused(db, conn, at, **kw) -> pacing.PaceRefused:
    with pytest.raises(pacing.PaceRefused) as raised:
        pacing.check_account_pace(db, conn, at, **kw)
    return raised.value


def test_gap_refuses_at_9_59_and_allows_at_10_00_on_both_sides(db, account):
    user, conn = account
    _row(db, user, conn, T)
    gap = pacing.min_gap()

    after = _refused(db, conn, T + gap - timedelta(seconds=1))
    assert after.code == "posting_too_often"
    assert after.next_allowed_at == T + gap
    assert "@me" in after.message and "ban" in after.message
    assert _refused(db, conn, T - gap + timedelta(seconds=1)).code == "posting_too_often"

    pacing.check_account_pace(db, conn, T + gap)
    pacing.check_account_pace(db, conn, T - gap)


def test_web_schedules_and_ai_app_publishes_count_together(db, account):
    user, conn = account
    _row(db, user, conn, T, created_via="web")
    make_publish_task(
        db, user, connection=conn, status="success", created_via="mcp",
        created_at=T + 15 * MIN, completed_at=T + 20 * MIN,
    )

    refused = _refused(db, conn, T + 15 * MIN)
    assert refused.code == "posting_too_often"
    assert refused.next_allowed_at == T + 20 * MIN + pacing.min_gap()


def test_cancelled_skipped_and_nothing_out_rows_never_count(db, account):
    user, conn = account
    _row(db, user, conn, T, status="cancelled")
    _row(db, user, conn, T + MIN, status="skipped")
    _row(db, user, conn, T + 2 * MIN, status="failed", published_part_count=0)
    make_publish_task(db, user, connection=conn, status="failed", created_at=T + 3 * MIN)

    verdict = pacing.check_account_pace(db, conn, T + 2 * MIN)
    assert verdict.posts_in_window == 1

    # A thread that failed after part 1 went out is a post on the account.
    _row(db, user, conn, T + 30 * MIN, status="failed", published_part_count=1)
    assert _refused(db, conn, T + 35 * MIN).code == "posting_too_often"


def test_rolling_day_allows_the_cap_and_refuses_one_more_between_two_groups(db, account):
    user, conn = account
    cap = pacing.daily_cap()
    step = 20 * MIN
    first = [T + step * i for i in range(cap // 2)]
    second_start = first[-1] + 6 * 60 * MIN
    second = [second_start + step * i for i in range(cap - len(first))]
    for at in first + second[:-1]:
        _row(db, user, conn, at)

    # cap - 1 on the books: a future post between the two groups is the cap-th.
    between = first[-1] + 3 * 60 * MIN
    assert pacing.check_account_pace(db, conn, between).posts_in_window == cap

    _row(db, user, conn, second[-1])
    refused = _refused(db, conn, between)
    assert refused.code == "daily_post_limit"
    # Every window holding a time before T+24h also holds all `cap` rows (they
    # all start at T or later); the first window that sheds one starts after T.
    assert refused.next_allowed_at == T + pacing.DAY


def test_next_allowed_at_jumps_through_chained_conflicts(db, account):
    user, conn = account
    gap = pacing.min_gap()
    for at in (T, T + gap, T + 2 * gap):
        _row(db, user, conn, at)

    assert _refused(db, conn, T + gap / 2).next_allowed_at == T + 3 * gap


def test_identical_text_within_a_day_is_refused_even_for_the_same_post(db, account):
    user, conn = account
    post = make_post(db, user, content="Hello   World")
    make_publish_task(
        db, user, post=post, connection=conn, status="success",
        completed_at=T, resolved_parts=[{"text": "Hello   World", "media_ids": []}],
    )

    refused = _refused(db, conn, T + 2 * 60 * MIN, texts=["hello world"], exclude_post_id=post.id)
    assert refused.code == "duplicate_content"
    assert refused.next_allowed_at == T + pacing.DAY
    pacing.check_account_pace(db, conn, T + pacing.DAY, texts=["hello world"])
    pacing.check_account_pace(db, conn, T + 2 * 60 * MIN, texts=["hello world, again"])


def test_a_posts_own_queued_row_does_not_clash_with_it(db, account):
    user, conn = account
    queued = _row(db, user, conn, T)

    pacing.check_account_pace(db, conn, T + MIN, exclude_post_id=queued.post_id)


def test_batch_items_not_yet_stored_count(db, account):
    _user, conn = account
    extra = [pacing.Instant(T, uuid4(), "")]

    assert _refused(db, conn, T + MIN, extra=extra).code == "posting_too_often"


async def test_preflight_refuses_a_post_inside_the_gap_with_the_next_slot(
    db, fake_redis, solo, real_mcp_guards
):
    """The tool answer: nothing minted, the rule named, the slot given."""
    from app.mcp.tools_publish import preflight_publish

    user, connection, _grant = solo
    soon = datetime.now(timezone.utc) + 5 * MIN
    _row(db, user, connection, soon, created_via="web")
    post = make_post(db, user, content="a different post")

    with pytest.raises(ToolError) as raised:
        await preflight_publish(post_id=str(post.id))

    body = _error(raised)
    assert body["code"] == "posting_too_often"
    assert datetime.fromisoformat(body["next_allowed_at"]) == soon + pacing.min_gap()
    assert "confirmation_token" not in body


# --------------------------------------------------------------------------- #
# The two lanes
# --------------------------------------------------------------------------- #
def test_a_reply_moves_neither_the_post_gap_nor_the_post_cap(db, account):
    """Replies are off this budget entirely.

    Both rules, because they are filtered in the same place and a half-applied
    predicate would still pass a gap-only test: a reply seconds old does not
    hold a post back, and a day of replies past the 30 leaves the window empty.
    """
    user, conn = account
    cap = pacing.daily_cap()
    _reply_row(db, user, conn, T)

    pacing.check_account_pace(db, conn, T + timedelta(seconds=1))

    for i in range(cap + 1):
        _reply_row(db, user, conn, T + (i + 1) * MIN)
    verdict = pacing.check_account_pace(db, conn, T + 2 * MIN)
    assert verdict.posts_in_window == 1, "the candidate itself and nothing else"


def test_a_post_moves_neither_the_reply_gap_nor_the_reply_cap(db, account):
    """The mirror. The cap half is built from ``extra`` rather than rows: a
    bare ``pacing.Instant`` is a POST instant, which is exactly what must not
    count, and 50+ of them cost no inserts."""
    user, conn = account
    cap = reply_pacing.reply_daily_cap()
    _row(db, user, conn, T)

    reply_pacing.check_reply_pace(db, conn, T + timedelta(seconds=1))

    posts = [pacing.Instant(T + (i + 1) * MIN, uuid4(), "") for i in range(cap + 1)]
    verdict = reply_pacing.check_reply_pace(
        db, conn, T + timedelta(seconds=30), extra=posts
    )
    assert verdict.posts_in_window == 1


def test_duplicate_text_is_the_one_rule_the_two_lanes_still_share(db, account):
    """"great post!" fifty times is a timeline problem whatever it answers.

    So the duplicate scan reads every delivery on the account from BOTH sides —
    a reply's copy refuses a post and a post's copy refuses a reply — and the
    reply lane keeps the shared ``duplicate_content`` code rather than getting
    a reply-flavoured one. This is deliberately the one place the split stops.
    """
    user, conn = account
    copy = "one copy"
    landed_post = make_post(db, user, content=copy)
    make_publish_task(
        db, user, post=landed_post, connection=conn, status="success",
        completed_at=T, resolved_parts=[{"text": copy, "media_ids": []}],
    )
    landed_reply = make_post(db, user, content=copy, reply_to_platform_post_id=PARENT)
    make_publish_task(
        db, user, post=landed_reply, connection=conn, status="success",
        completed_at=T + 30 * MIN, resolved_parts=[{"text": copy, "media_ids": []}],
    )

    # A POST refused by the REPLY's copy — and the cure is the reply's own row
    # plus 24 hours, i.e. the reply is what the post lane measured against.
    as_post = _refused(db, conn, T + 6 * 60 * MIN, texts=[copy])
    assert as_post.code == "duplicate_content"
    assert as_post.next_allowed_at == T + 30 * MIN + pacing.DAY

    # A REPLY refused by the POST's copy, under the same code.
    with pytest.raises(pacing.PaceRefused) as raised:
        reply_pacing.check_reply_pace(db, conn, T + 6 * 60 * MIN, texts=[copy])
    as_reply = raised.value
    assert as_reply.code == "duplicate_content"
    assert as_reply.next_allowed_at == T + 30 * MIN + pacing.DAY

    # Different copy, same account: neither lane objects.
    pacing.check_account_pace(db, conn, T + 6 * 60 * MIN, texts=["another copy"])
    reply_pacing.check_reply_pace(db, conn, T + 6 * 60 * MIN, texts=["another copy"])


def test_is_reply_is_read_from_the_post_not_from_created_via(db, account):
    """The lane comes from the outer join on ``Post``, and only from there.

    A reply drafted in the web composer is ``created_via="web"`` and must still
    land on the reply budget; an AI app's ordinary post is ``"mcp"`` and must
    not. Reading the surface instead of the target would get both backwards.
    """
    user, conn = account
    web_reply = make_post(
        db, user, content="composed in the web app", reply_to_platform_post_id=PARENT
    )
    make_scheduled_post(db, user, web_reply, conn, scheduled_at=T, created_via="web")
    ai_post = make_post(db, user, content="an AI app's ordinary post")
    make_publish_task(
        db, user, post=ai_post, connection=conn, status="success",
        created_via="mcp", completed_at=T + 60 * MIN,
    )

    lanes = {
        instant.post_id: instant.is_reply
        for instant in pacing.account_delivery_instants(
            db, conn.id, T - pacing.DAY, T + pacing.DAY
        )
    }

    assert lanes[web_reply.id] is True
    assert lanes[ai_post.id] is False
