"""What the drawer and the Data page read back — the three rules a review found
broken and nothing else could have caught.

* the keyset reaches the UNDATED tail (a media-only row with no timestamp sorts
  last, and its cursor carries no date);
* ``coverage`` on a content page is the REQUESTED stream only. It carries
  no ``exhausted``: no provider cursor is stored — nothing resumes from anywhere, so
  "this timeline ran out" is not a state any surface has to carry;
* the account is dated by its last refresh (``refresh.refreshed_at``), and the
  card's "why" comes out of the same row as its status.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.models.x_import import XImportedPost
from app.services.x_data import read
from tests.factories import make_user, make_x_connection


@pytest.fixture()
def ctx(db):
    user = make_user(db)
    connection = make_x_connection(
        db, user, platform_user_id="111222333", platform_username="me_user"
    )
    return user, connection


def _post(db, connection, post_id: str, posted_at, *, text=None):
    row = XImportedPost(
        user_id=connection.user_id,
        social_connection_id=connection.id,
        platform_post_id=post_id,
        text=f"post {post_id}" if text is None else text,
        posted_at=posted_at,
        media_type="TEXT",
    )
    db.add(row)
    db.commit()
    return row


def _landed_run(db, user, connection, *, status="completed", started_at=None, **kw):
    """A refresh run already landed (``insert_completed_run`` went with the import)."""
    from app.models.x_import import XImportRun

    now = datetime.now(timezone.utc)
    run = XImportRun(
        user_id=user.id, social_connection_id=connection.id, kind="refresh",
        trigger="user", status=status, credit_budget=0, requested_posts=0, requested_replies=0,
        started_at=started_at or now, completed_at=now, **kw,
    )
    db.add(run)
    db.commit()
    return run


# --------------------------------------------------------------------------- #
# The voice gate
# --------------------------------------------------------------------------- #
def test_voice_ready_counts_posts_with_text_not_vectors(db, ctx):
    """The account page's voice card and the writer must agree.

    Both gate on `voice_corpus.voice_corpus_counts` -> `voice.voice_post_count`:
    archive posts WITH text, vectors or not. A media-only post has no style to
    learn from, so an archive of those is not a corpus.
    """
    from app.services.x_data.voice import VOICE_MIN_POSTS

    _user, connection = ctx
    at = datetime(2026, 8, 1, tzinfo=timezone.utc)
    # Enough rows to clear the gate on the raw total, none of them with text.
    for i in range(VOICE_MIN_POSTS):
        _post(db, connection, f"m{i}", at, text="")

    summary = read.summary(db, connection, actor=None)
    assert summary["totals"]["posts"] == VOICE_MIN_POSTS
    assert summary["voice_ready"] is False, "a media-only archive is not a corpus"

    for i in range(VOICE_MIN_POSTS):
        _post(db, connection, f"v{i}", at)  # text, no vector

    assert read.summary(db, connection, actor=None)["voice_ready"] is True


# --------------------------------------------------------------------------- #
# Keyset
# --------------------------------------------------------------------------- #
def test_the_undated_tail_is_reachable_after_the_dated_rows(db, ctx):
    """A media-only row with no timestamp used to be unreachable after page 1.

    ``posted_at < :before`` is NULL for a NULL row, so the undated tail was
    filtered out of every page after the first; and once the cursor itself came
    off an undated row there was no date to send, so the caller got page 1 back
    forever.
    """
    _user, connection = ctx
    now = datetime(2026, 8, 1, 12, 0, tzinfo=timezone.utc)
    _post(db, connection, "d1", now)
    _post(db, connection, "d2", now - timedelta(days=1))
    _post(db, connection, "u1", None)
    _post(db, connection, "u2", None)

    first = read.list_content(db, connection.id, stream="posts", limit=2)
    assert [i["id"] for i in first["items"]] == ["d1", "d2"]
    assert first["has_more"] is True

    # Cursor off the last DATED row — the undated tail must now be reachable.
    second = read.list_content(
        db, connection.id, stream="posts", limit=2,
        before_posted_at=now - timedelta(days=1), before_id="d2",
    )
    tail = [i["id"] for i in second["items"]]
    assert tail == ["u2", "u1"], "the undated rows follow the dated ones"

    # Cursor off an UNDATED row: no date to send, only the id.
    third = read.list_content(
        db, connection.id, stream="posts", limit=2, before_id="u2",
    )
    assert [i["id"] for i in third["items"]] == ["u1"]
    assert third["has_more"] is False


def test_a_page_of_content_reports_only_its_own_streams_coverage(db, ctx):
    _user, connection = ctx
    _post(db, connection, "d1", datetime(2026, 8, 1, tzinfo=timezone.utc))

    page = read.list_content(db, connection.id, stream="posts", limit=10)

    assert page["coverage"]["total"] == 1


def test_coverage_carries_no_exhausted_flag_any_more(db, ctx):
    """No cursor is stored, so there is no flag.

    The drawer used it to disable the deep import for a stream whose timeline had
    run out — a stepper pinned at 0 behind "Nothing older left on X.". Under the
    one-number model such a run is simply allowed: it saves nothing and costs the
    1-credit minimum, which is a price the user can read.
    """
    _user, connection = ctx
    _post(db, connection, "d1", datetime(2026, 8, 1, tzinfo=timezone.utc))

    page = read.list_content(db, connection.id, stream="posts", limit=10)
    assert "exhausted" not in page["coverage"]

    summary = read.summary(db, connection, actor=None)
    assert "exhausted" not in summary["coverage"]["posts"]
    assert "exhausted" not in summary["coverage"]["replies"]


# --------------------------------------------------------------------------- #
# The run payload — a failure has to be readable where it is read
# --------------------------------------------------------------------------- #
def test_the_run_list_carries_the_failure_sentence_not_only_the_code():
    """``error_message`` is BASE, not detail.

    The history list is the surface a user reads to find out why a run went red,
    and it never asks for ``detail`` — so the drawer could show a red row with
    no reason in it. ``result_json`` stays detail-only: one sentence per row is
    affordable on a page of 50 runs, every stop reason of every stream is not.
    """
    from uuid import uuid4

    from app.models.x_import import XImportRun

    sentence = "This run failed unexpectedly. Please try again."
    run = XImportRun(
        id=uuid4(), kind="import", trigger="user", mode="update", status="failed",
        error_code="internal", error_message=sentence,
        created_at=datetime(2026, 9, 18, tzinfo=timezone.utc),
    )

    listed = read.serialize_run(run)

    assert listed["error_message"] == sentence
    assert listed["error_code"] == "internal"
    assert "result_json" not in listed, "the list still never ships the stop reasons"
    assert read.serialize_run(run, detail=True)["error_message"] == sentence


def test_the_connector_card_explains_a_failed_refresh(db, ctx):
    """One aggregate query per accounts page, so the card's "why" must come out
    of the same row as its status — otherwise the page is back to a query per
    card to say anything more than red."""
    user, connection = ctx
    sentence = "This run failed unexpectedly. Please try again."
    _landed_run(db, user, connection, status="failed", error_code="internal",
                error_message=sentence)

    card = read.data_summaries_for_connections(db, [connection.id])[connection.id]

    assert card["last_status"] == "failed"
    assert card["last_error_code"] == "internal"
    assert card["last_error_message"] == sentence


def test_the_run_list_says_what_a_refresh_with_nothing_new_still_did():
    """A refresh that saved no new post still re-read the held posts' numbers
    and recorded the follower count: the Activity row says so, never only
    "nothing new"."""
    from uuid import uuid4

    from app.models.x_import import XImportRun

    run = XImportRun(
        id=uuid4(), kind="refresh", trigger="user", status="completed",
        result_json={"posts": {"new": 0, "refreshed": 42}, "followers": 1234},
        created_at=datetime(2026, 11, 21, tzinfo=timezone.utc),
    )
    listed = read.serialize_run(run)
    assert listed["refreshed_posts"] == 42
    assert listed["followers"] == 1234

    older = XImportRun(id=uuid4(), kind="update", trigger="user", status="completed",
                       created_at=datetime(2026, 9, 1, tzinfo=timezone.utc))
    assert read.serialize_run(older)["refreshed_posts"] == 0
    assert read.serialize_run(older)["followers"] is None


def test_the_card_dates_posts_held_from_an_import_before_any_refresh(db, ctx):
    """Posts held from the import days with no refresh since: the card says
    "Data from <date>" off the last successful run of any kind, not "never"."""
    user, connection = ctx
    landed = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=20)
    from app.models.x_import import XImportRun

    db.add(XImportRun(
        user_id=user.id, social_connection_id=connection.id, kind="import", mode="import",
        trigger="user", status="completed", credit_budget=0, requested_posts=0,
        requested_replies=0, started_at=landed, completed_at=landed,
    ))
    db.commit()

    card = read.data_summaries_for_connections(db, [connection.id])[connection.id]

    assert card["refreshed_at"] is None
    assert card["data_from"] == landed


# --------------------------------------------------------------------------- #
# Data age — per stream, from the one service that defines it
# --------------------------------------------------------------------------- #
def test_the_summary_dates_the_account_from_its_last_refresh(db, ctx):
    """One freshness stamp for the account: the START of its last successful
    refresh (``refresh.refreshed_at``) — per-stream dates went with the import.
    A page of content counts rows and knows nothing about runs."""
    user, connection = ctx
    started = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=10)
    _landed_run(db, user, connection, started_at=started)

    summary = read.summary(db, connection, actor=None)

    assert summary["refreshed_at"] == started
    assert summary["next_free_at"] == started + timedelta(hours=1)
    page = read.list_content(db, connection.id, stream="posts", limit=10)
    assert page["coverage"].get("last_import_at") is None
