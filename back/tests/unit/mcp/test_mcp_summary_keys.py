"""Keys an agent needs to tell "we looked and found none" from "we never looked".

Every case here is an answer that was technically true and read as its opposite:

* ``get_archive_summary`` counted the POSTS with no metrics and said nothing
  about the replies, so a reply archive full of legacy stubs looked complete;
* it never said whether the account has a writing corpus at all, so an agent
  offering to write "in your voice" could not know there was nothing to learn
  from;
* ``last_run`` listed every ``new_*`` counter whatever the run walked, so a
  posts-only import reported "0 new replies to your posts" — which reads as
  "nothing came in" when nothing looked.

The rule the whole file pins: a number is published only for what was actually
looked at, and an absent key is the default — never a zero standing in for
"unknown".
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.mcp.tools_accounts import get_archive_summary
from app.models.x_import import XImportedPost, XImportedReply, XImportRun
from app.services.x_data.voice import VOICE_MIN_POSTS
from tests.factories import make_credit_purchase, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db

_AT = datetime(2026, 8, 10, tzinfo=timezone.utc)


@pytest.fixture()
def account(db, monkeypatch):
    """A funded user, one X account, every tool call running as them."""
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    conn = make_x_connection(
        db, user, platform_user_id="1", platform_username="owner"
    )
    as_caller(monkeypatch, db, user)
    return user, conn


def _post(db, conn, *, stub=False, provisional=False, text="a post"):
    """An imported post. ``stub=True`` is the legacy stub's shape: no metrics, no link."""
    post_id = str(uuid.uuid4().int)[:19]
    db.add(XImportedPost(
        user_id=conn.user_id,
        social_connection_id=conn.id,
        platform_post_id=post_id,
        text=text,
        posted_at=_AT,
        provisional=provisional,
        permalink=None if stub else f"https://x.com/owner/status/{post_id}",
    ))


def _reply(db, conn, *, stub=False):
    reply_id = str(uuid.uuid4().int)[:19]
    db.add(XImportedReply(
        user_id=conn.user_id,
        social_connection_id=conn.id,
        platform_post_id=reply_id,
        text="a reply",
        posted_at=_AT,
        parent_post_id="p1",
        parent_text="a parent",
        provisional=False,
        permalink=None if stub else f"https://x.com/i/web/status/{reply_id}",
    ))


def _run(db, conn, *, streams, **counters) -> XImportRun:
    at = datetime.now(timezone.utc) - timedelta(hours=2)
    row = XImportRun(
        user_id=conn.user_id,
        social_connection_id=conn.id,
        kind="import",
        trigger="mcp",
        mode="update",
        status="completed",
        requested_posts=0,
        requested_replies=0,
        created_at=at,
        started_at=at,
        completed_at=at,
        # The charge can never exceed the hold (`ck_x_import_runs_charge_le_budget`).
        credit_budget=2,
        credits_charged=1,
        result_json=None if streams is None else {"streams": list(streams)},
        **counters,
    )
    db.add(row)
    db.flush()
    return row


async def _summary(db):
    db.flush()
    return (await get_archive_summary())["accounts"][0]


# --------------------------------------------------------------------------- #
# without_metrics — both halves of the archive
# --------------------------------------------------------------------------- #
async def test_replies_report_their_legacy_stubs_beside_the_posts(
    db, fake_redis, account
):
    _user, conn = account
    _post(db, conn, stub=True)
    _post(db, conn)
    for _ in range(3):
        _reply(db, conn, stub=True)
    _reply(db, conn)

    body = await _summary(db)

    assert body["posts"]["without_metrics"] == 1
    assert body["replies"]["without_metrics"] == 3
    # The stubs are still counted in the archive — the key says how many of the
    # total cannot be ranked, not how many are missing.
    assert body["posts"]["total"] == 2 and body["replies"]["total"] == 4


async def test_a_post_published_since_the_last_refresh_counts_as_without_metrics(
    db, fake_redis, account
):
    """Its item says ``metrics_available: false``; the summary said 0 (call:4292)."""
    _user, conn = account
    _post(db, conn)
    _post(db, conn, provisional=True)

    assert (await _summary(db))["posts"]["without_metrics"] == 1


# --------------------------------------------------------------------------- #
# voice_ready / voice_refreshed_at
# --------------------------------------------------------------------------- #
async def test_voice_ready_is_absent_until_there_is_a_corpus_to_learn_from(
    db, fake_redis, account
):
    """Absent, never ``false`` — "absent key = default" is the tool's rule."""
    _user, conn = account
    for _ in range(VOICE_MIN_POSTS - 1):
        _post(db, conn)

    body = await _summary(db)

    assert "voice_ready" not in body
    assert body["voice_refreshed_at"] is None


async def test_voice_ready_counts_posts_with_text_not_vectors(
    db, fake_redis, account
):
    """The gate the chat agent itself uses (``voice.voice_post_count``): a post
    with text counts; a media-only post without text has no
    style to learn from."""
    _user, conn = account
    for _ in range(VOICE_MIN_POSTS):
        _post(db, conn, text="")

    assert "voice_ready" not in await _summary(db)

    for _ in range(VOICE_MIN_POSTS):
        _post(db, conn)
    conn.voice_refreshed_at = datetime(2026, 9, 1, tzinfo=timezone.utc)

    body = await _summary(db)

    assert body["voice_ready"] is True
    assert body["voice_refreshed_at"].startswith("2026-09-01T")


# --------------------------------------------------------------------------- #
# last_run: what it walked, and what it picked up on the way
# --------------------------------------------------------------------------- #
async def test_last_run_reports_new_only_for_the_streams_it_walked(
    db, fake_redis, account
):
    """A posts-only run must not answer "0 new received replies".

    Nothing looked at the replies to the user's posts, and a zero there reads
    as "nothing came in" — the opposite of the truth, and exactly the answer that stops an
    agent offering the import the user needs.
    """
    _user, conn = account
    _run(db, conn, streams=("posts",), new_posts=3)

    last = (await _summary(db))["last_run"]

    assert last["new"] == {"posts": 3}
    assert "also_saved" not in last


async def test_a_by_product_of_the_walk_is_reported_apart_from_coverage(
    db, fake_redis, account
):
    """The posts walk saves the replies it meets, and that is not coverage.

    Dropping the number would lose rows the user was charged for; reporting it
    under `new` would claim the replies stream was walked. It goes under
    `also_saved`, which an agent cannot read as coverage.
    """
    _user, conn = account
    _run(db, conn, streams=("posts",), new_posts=3, new_replies=2, new_received_replies=0)

    last = (await _summary(db))["last_run"]

    assert last["new"] == {"posts": 3}
    assert last["also_saved"] == {"replies": 2}


async def test_a_run_that_recorded_no_streams_still_reports_every_counter(
    db, fake_redis, account
):
    """"We cannot tell which ran" must not become "none of them did".

    Rows written before `result_json["streams"]` existed have no walked set, so
    all three are reported — the old behaviour, kept exactly where it is right.
    """
    _user, conn = account
    _run(db, conn, streams=None, new_posts=1)

    last = (await _summary(db))["last_run"]

    assert set(last["new"]) == {"posts", "replies", "received_replies"}
    assert last["new"]["posts"] == 1
    assert "also_saved" not in last
