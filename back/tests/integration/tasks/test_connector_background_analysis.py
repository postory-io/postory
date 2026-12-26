"""Connector background-analysis state machine (Threads + Bluesky).

`run_threads_background_analysis` / `run_bluesky_background_analysis` are the jobs that
walk a connection through `fetching_posts -> analyzing_style -> fetching_replies ->
building_voice -> completed`, writing the fetched posts/replies that later
readers use. The invariants pinned here:

* a failed/empty fetch must NEVER destroy the last good `last_posts` sync;
* the `reply_permission` tri-state — a transient `None` must not clobber a known verdict,
  a definite `False` must be written — because garbage here surfaces two domains away as a
  false Social-Shield "risk" verdict;
* a dead token bails BEFORE any fetch; an unexpected error rolls back and records a
  truncated `processing_error` instead of leaving the row wedged at `processing`;
* Bluesky feeds analyze ORIGINALS only while storing the FULL feed in `last_posts`.

Boundary: the fetch/LLM collaborators are faked at their seams; the task opens
its own `SessionLocal` (rebound to the test transaction), so the DB writes are real.
"""

from __future__ import annotations


import pytest

from app.models.social_connection import SocialConnection
from app.services.connectors import analysis as connectors_analysis
from app.services.connectors import background_analysis
from tests.factories import make_bluesky_connection, make_threads_connection

THREADS_API_BASE = "https://graph.threads.net/v1.0"

PRIOR_POSTS = [
    {"id": "p1", "text": "old one", "timestamp": "2026-07-01T00:00:00Z"},
    {"id": "p2", "text": "old two", "timestamp": "2026-07-02T00:00:00Z"},
]
FRESH_POSTS = [
    {"id": "n1", "text": "new one", "timestamp": "2026-07-10T00:00:00Z"},
    {"id": "n2", "text": "new two", "timestamp": "2026-07-11T00:00:00Z"},
]


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _aret(value):
    async def _f(*_a, **_kw):
        return value

    return _f


def _araise(exc):
    async def _f(*_a, **_kw):
        raise exc

    return _f


def _patch_threads(
    monkeypatch,
    *,
    posts=FRESH_POSTS,
    replies=([], True),
    followers=1234,
):
    """Fake every collaborator `run_threads_background_analysis` reaches."""
    monkeypatch.setattr(background_analysis, "fetch_threads_posts_and_insights", _aret(posts))
    monkeypatch.setattr(background_analysis, "fetch_threads_replies", _aret(replies))
    monkeypatch.setattr(background_analysis, "fetch_threads_followers_count", _aret(followers))
    monkeypatch.setattr(connectors_analysis, "analyze_bio_and_niches", _aret({"bio": "enriched"}))


def _watch_transaction(monkeypatch, module) -> dict:
    """Whether the task's session is in a transaction while the voice model runs."""
    from sqlalchemy.orm import object_session

    seen: dict = {}
    enrich = connectors_analysis.enrich_bio_best_effort

    async def _enrich(connection, posts, **kw):
        seen["session"] = object_session(connection)
        return await enrich(connection, posts, **kw)

    async def _analyze(_posts, _bio):
        seen["open"] = seen["session"].in_transaction()
        return {"bio": "enriched"}

    monkeypatch.setattr(module, "enrich_bio_best_effort", _enrich)
    monkeypatch.setattr(connectors_analysis, "analyze_bio_and_niches", _analyze)
    return seen


def _reload(db, conn_id) -> SocialConnection:
    """Re-read the row the task wrote through its own session."""
    db.expire_all()
    return db.query(SocialConnection).filter_by(id=conn_id).first()


# --------------------------------------------------------------------------- #
# Threads
# --------------------------------------------------------------------------- #
async def test_threads_happy_path_walks_to_completed(db, user, monkeypatch):
    """Terminal state after a clean run — status/stage/error/counts all set.
    The voice profile comes with the bio."""
    import app.services.connectors as connectors

    _patch_threads(monkeypatch, replies=([{"id": "r1", "text": "hi"}], True))

    conn = make_threads_connection(
        db, user, last_posts=None, reply_permission=None,
        processing_status="processing", processing_stage="fetching_posts",
    )

    await connectors.run_threads_background_analysis(user.id, conn.id, skip_profile_fetch=True)

    row = _reload(db, conn.id)
    assert row.processing_status == "completed"
    assert row.processing_stage is None
    assert row.processing_error is None
    assert row.posts_fetched_count == len(FRESH_POSTS)
    assert row.replies_fetched_count == 1
    assert row.new_posts_trained is None
    assert row.followers_count == 1234
    assert row.last_posts == FRESH_POSTS
    assert row.reply_permission is True
    assert row.enriched_bio == "enriched"


async def test_threads_voice_call_holds_no_transaction(db, user, monkeypatch):
    import app.services.connectors as connectors

    _patch_threads(monkeypatch)
    seen = _watch_transaction(monkeypatch, background_analysis)
    conn = make_threads_connection(
        db, user, last_posts=PRIOR_POSTS, processing_status="processing", processing_stage="fetching_posts",
    )

    await connectors.run_threads_background_analysis(user.id, conn.id, skip_profile_fetch=True)

    assert seen["open"] is False
    row = _reload(db, conn.id)
    assert (row.processing_status, row.enriched_bio, row.last_posts) == ("completed", "enriched", FRESH_POSTS)


async def test_threads_scan_refresh_skips_connector_llm(
    db, user, monkeypatch
):
    """A scan refresh needs fresh account evidence, not a rebuilt voice profile."""
    import app.services.connectors as connectors

    _patch_threads(monkeypatch, replies=([{"id": "r1", "text": "hi"}], True))
    # Recording spies, NOT raising ones: enrich_bio_best_effort swallows any
    # exception from the LLM seam, so a raising spy can't guard this path —
    # the run would complete and the assertions below would still pass.
    forbidden_calls: list[str] = []

    async def _spy_analyze(posts, bio):
        forbidden_calls.append("llm")
        return {"bio": "MUST NOT APPEAR"}

    monkeypatch.setattr(connectors_analysis, "analyze_bio_and_niches", _spy_analyze)

    conn = make_threads_connection(
        db,
        user,
        last_posts=PRIOR_POSTS,
        enriched_bio="keep me",
        new_posts_trained=7,
        processing_status="processing",
        processing_stage="fetching_posts",
    )

    await connectors.run_threads_background_analysis(
        user.id,
        conn.id,
        skip_profile_fetch=True,
        skip_enrichment=True,
    )

    row = _reload(db, conn.id)
    assert row.processing_status == "completed"
    assert row.last_posts == FRESH_POSTS
    assert row.replies_fetched_count == 1
    assert row.enriched_bio == "keep me"
    assert row.new_posts_trained == 7
    assert forbidden_calls == []


async def test_threads_skip_profile_fetch_stamps_followers_without_me_call(
    db, user, monkeypatch
):
    """Connect path skips GET /me but still fetches followers + stamps refresh time."""
    import app.services.connectors as connectors

    _patch_threads(monkeypatch, followers=999)
    conn = make_threads_connection(
        db, user, followers_count=1, profile_refreshed_at=None,
        processing_status="processing", processing_stage="fetching_posts",
    )

    with monkeypatch.context() as m:
        import httpx

        m.setattr(httpx, "AsyncClient", _no_client())
        await connectors.run_threads_background_analysis(
            user.id, conn.id, skip_profile_fetch=True
        )

    row = _reload(db, conn.id)
    assert row.followers_count == 999
    assert row.profile_refreshed_at is not None
    assert row.processing_status == "completed"


async def test_threads_failed_follower_refresh_preserves_cache_but_reports_failure(
    db, user, monkeypatch
):
    """A cached count may render in Insights but must not masquerade as fresh."""
    import app.services.connectors as connectors

    _patch_threads(monkeypatch, followers=None)
    conn = make_threads_connection(
        db,
        user,
        followers_count=777,
        processing_status="processing",
        processing_stage="fetching_posts",
    )

    metadata = await connectors.run_threads_background_analysis(
        user.id, conn.id, skip_profile_fetch=True, skip_enrichment=True
    )

    row = _reload(db, conn.id)
    assert metadata == {"profile_status": "failed"}
    assert row.followers_count == 777
    assert row.processing_status == "completed"
    assert "follower count" in row.processing_error.lower()
    assert row.processing_error_code == "threads_followers_stale"
    assert "may be out of date" in row.processing_error.lower()


async def test_threads_early_token_refresh_failure_reports_profile_failure(
    db, user, monkeypatch
):
    """A dead token records the reconnect error and fetches nothing; recent
    cached data must not make its followers fresh."""
    from datetime import datetime, timezone

    import app.services.connectors as connectors
    import app.services.token_refresh as token_refresh

    fetched = []

    async def _spy_posts(*_a, **_kw):
        fetched.append(1)
        return FRESH_POSTS

    _patch_threads(monkeypatch)
    monkeypatch.setattr(background_analysis, "fetch_threads_posts_and_insights", _spy_posts)
    monkeypatch.setattr(token_refresh, "ensure_threads_token_fresh", _aret(False))
    conn = make_threads_connection(
        db,
        user,
        followers_count=777,
        last_posts=[
            {
                "id": "cached",
                "text": "recent cached post",
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
        ],
        processing_status="processing",
        processing_stage="fetching_posts",
    )

    metadata = await connectors.run_threads_background_analysis(
        user.id, conn.id, skip_profile_fetch=True, skip_enrichment=True
    )

    row = _reload(db, conn.id)
    assert metadata == {"profile_status": "failed"}
    assert row.followers_count == 777, "Insights keeps the last-known count"
    assert fetched == []
    assert row.processing_status == "error"
    assert row.processing_stage is None
    assert "reconnect" in row.processing_error.lower()
    assert row.processing_error_code == "threads_token_expired"


async def test_threads_live_oauth_rejection_marks_connection_expired(
    db, user, monkeypatch
):
    """A code-190 discovered after the wall-clock gate must fix stored token state."""
    import app.services.connectors as connectors

    _patch_threads(monkeypatch)
    monkeypatch.setattr(
        background_analysis,
        "fetch_threads_followers_count",
        _araise(connectors.ThreadsTokenExpired()),
    )
    conn = make_threads_connection(
        db,
        user,
        token_status="valid",
        processing_status="processing",
        processing_stage="fetching_posts",
    )

    metadata = await connectors.run_threads_background_analysis(
        user.id, conn.id, skip_profile_fetch=True
    )

    row = _reload(db, conn.id)
    assert metadata == {"profile_status": "failed"}
    assert row.token_status == "expired"
    assert row.processing_status == "error"
    assert row.processing_stage is None
    assert "reconnect" in row.processing_error.lower()
    assert row.processing_error_code == "threads_token_expired"


async def test_threads_profile_refresh_500_keeps_profile_and_completes(
    db, user, monkeypatch, mock_http
):
    """A 500 on GET /me leaves username/bio untouched and the run still completes."""
    import app.services.connectors as connectors

    _patch_threads(monkeypatch)
    mock_http.route(method="GET", url__startswith=f"{THREADS_API_BASE}/me").respond(500)

    conn = make_threads_connection(
        db, user, platform_username="original_handle", bio="original bio",
        processing_status="processing", processing_stage="fetching_posts",
    )

    await connectors.run_threads_background_analysis(user.id, conn.id, skip_profile_fetch=False)

    row = _reload(db, conn.id)
    assert row.platform_username == "original_handle"
    assert row.bio == "original bio"
    assert row.processing_status == "completed"


async def test_threads_replies_fetch_raises_leaves_stored_verdict(db, user, monkeypatch):
    """A reply-endpoint hiccup must not fail the sync nor touch last_replies/perm."""
    import app.services.connectors as connectors

    _patch_threads(monkeypatch)
    monkeypatch.setattr(
        background_analysis, "fetch_threads_replies", _araise(RuntimeError("meta down"))
    )
    prior_replies = [{"id": "old", "text": "kept"}]
    conn = make_threads_connection(
        db, user, reply_permission=True, last_replies=prior_replies,
        processing_status="processing", processing_stage="fetching_posts",
    )

    await connectors.run_threads_background_analysis(user.id, conn.id, skip_profile_fetch=True)

    row = _reload(db, conn.id)
    assert row.processing_status == "completed"
    assert row.last_replies == prior_replies
    assert row.reply_permission is True


async def test_threads_reply_verdict_none_does_not_clobber_true(db, user, monkeypatch):
    """A transient None verdict must leave a stored True intact (tri-state seam)."""
    import app.services.connectors as connectors
    from app.services.threads_fetch import ThreadsFetchItems

    prior_replies = [{"id": "old", "text": "kept", "views": 12}]
    _patch_threads(
        monkeypatch,
        replies=(ThreadsFetchItems([], source_complete=False), None),
    )
    conn = make_threads_connection(
        db, user, reply_permission=True, last_replies=prior_replies,
        processing_status="processing", processing_stage="fetching_posts",
    )

    await connectors.run_threads_background_analysis(user.id, conn.id, skip_profile_fetch=True)

    row = _reload(db, conn.id)
    assert row.reply_permission is True
    assert row.last_replies == prior_replies
    assert row.replies_fetched_count is None
    assert "Some reply data may be incomplete" in row.processing_error
    assert row.processing_error_code == "threads_replies_partial"


async def test_threads_partial_reply_metrics_keep_last_known_values(
    db, user, monkeypatch
):
    """A missing metric must not erase a previously fetched Connector Insight."""
    import app.services.connectors as connectors
    from app.services.threads_fetch import ThreadsFetchItems

    replies = ThreadsFetchItems(
        [
            {
                "id": "r1",
                "text": "fresh",
                "insights_available": True,
                "insights_complete": False,
                "insights_metrics_available": ["likes"],
                "likes": 3,
                "views": 0,
            }
        ],
        insights_complete=False,
    )
    _patch_threads(monkeypatch, replies=(replies, True))
    conn = make_threads_connection(
        db,
        user,
        last_replies=[{"id": "r1", "text": "old", "likes": 1, "views": 44}],
        reply_permission=True,
        processing_status="processing",
        processing_stage="fetching_posts",
    )

    await connectors.run_threads_background_analysis(
        user.id, conn.id, skip_profile_fetch=True
    )

    row = _reload(db, conn.id)
    assert row.last_replies[0]["likes"] == 3
    assert row.last_replies[0]["views"] == 44
    assert "last available values" in row.processing_error
    assert row.processing_error_code == "threads_reply_metrics_partial"


async def test_threads_reply_verdict_false_is_written(db, user, monkeypatch):
    """A definite False verdict IS persisted — a genuinely missing scope must show."""
    import app.services.connectors as connectors

    _patch_threads(monkeypatch, replies=([], False))
    conn = make_threads_connection(
        db, user, reply_permission=True,
        processing_status="processing", processing_stage="fetching_posts",
    )

    await connectors.run_threads_background_analysis(user.id, conn.id, skip_profile_fetch=True)

    row = _reload(db, conn.id)
    assert row.reply_permission is False


async def test_threads_empty_fetch_with_prior_posts_preserves_and_warns(
    db, user, monkeypatch
):
    """Empty fetch against an account that HAD posts keeps them + freshness warning."""
    import app.services.connectors as connectors
    from app.services.threads_fetch import ThreadsFetchItems

    _patch_threads(
        monkeypatch,
        posts=ThreadsFetchItems([], source_complete=False),
    )
    conn = make_threads_connection(
        db, user, last_posts=PRIOR_POSTS,
        processing_status="processing", processing_stage="fetching_posts",
    )

    await connectors.run_threads_background_analysis(user.id, conn.id, skip_profile_fetch=True)

    row = _reload(db, conn.id)
    assert row.last_posts == PRIOR_POSTS
    assert row.processing_status == "completed"
    assert row.processing_error is not None
    assert "last successful sync" in row.processing_error.lower()
    assert row.processing_error_code == "threads_posts_fetch_failed_stale"


async def test_threads_failed_first_post_page_without_cache_marks_error(
    db, user, monkeypatch
):
    """A provider failure on a first run is not a genuinely empty account."""
    import app.services.connectors as connectors
    from app.services.threads_fetch import ThreadsFetchItems

    _patch_threads(
        monkeypatch,
        posts=ThreadsFetchItems([], source_complete=False),
    )
    conn = make_threads_connection(
        db, user, last_posts=None,
        processing_status="processing", processing_stage="fetching_posts",
    )

    await connectors.run_threads_background_analysis(
        user.id, conn.id, skip_profile_fetch=True
    )

    row = _reload(db, conn.id)
    assert row.last_posts is None
    assert row.processing_status == "error"
    assert "could not fetch fresh posts" in row.processing_error.lower()
    assert row.processing_error_code == "threads_posts_fetch_failed_empty"


async def test_threads_empty_fetch_without_prior_posts_accepts_empty(db, user, monkeypatch):
    """Empty fetch on a genuinely empty account stores [] with no error."""
    import app.services.connectors as connectors

    _patch_threads(monkeypatch, posts=[])
    conn = make_threads_connection(
        db, user, last_posts=None,
        processing_status="processing", processing_stage="fetching_posts",
    )

    await connectors.run_threads_background_analysis(user.id, conn.id, skip_profile_fetch=True)

    row = _reload(db, conn.id)
    assert row.last_posts == []
    assert row.processing_error is None
    assert row.processing_status == "completed"


async def test_threads_successful_empty_posts_still_refreshes_replies(
    db, user, monkeypatch
):
    """A reply-only account must not retain an old reply cache as fresh."""
    import app.services.connectors as connectors

    fresh_replies = ([{"id": "new", "text": "fresh reply"}], True)
    _patch_threads(monkeypatch, posts=[], replies=fresh_replies)
    conn = make_threads_connection(
        db,
        user,
        last_posts=PRIOR_POSTS,
        last_replies=[{"id": "old", "text": "stale reply"}],
        replies_fetched_count=1,
        processing_status="processing",
        processing_stage="fetching_posts",
    )

    await connectors.run_threads_background_analysis(
        user.id, conn.id, skip_profile_fetch=True
    )

    row = _reload(db, conn.id)
    assert row.last_posts == []
    assert row.last_replies == fresh_replies[0]
    assert row.replies_fetched_count == 1
    assert row.processing_status == "completed"


async def test_threads_connect_builds_the_voice_profile_free(db, user, monkeypatch):
    """The first profile comes from the connect call's one model answer."""
    import app.services.connectors as connectors

    _patch_threads(monkeypatch)
    voice = {"tone": "dry", "punctuation": "few", "casing": "lower", "length": "short",
             "emoji": "none", "hashtags": "none", "phrases": [], "examples": []}
    monkeypatch.setattr(
        connectors_analysis, "analyze_bio_and_niches", _aret({"bio": "enriched", "voice": voice})
    )
    conn = make_threads_connection(
        db, user, processing_status="processing", processing_stage="fetching_posts",
    )

    await connectors.run_threads_background_analysis(user.id, conn.id, skip_profile_fetch=True)

    row = _reload(db, conn.id)
    assert row.processing_status == "completed"
    assert row.voice_profile["tone"] == "dry"
    assert row.voice_refreshed_at is not None


async def test_threads_unexpected_error_rolls_back_and_truncates(db, user, monkeypatch):
    """An unexpected raise rolls back, then records processing_error capped at 500."""
    import app.services.connectors as connectors

    _patch_threads(monkeypatch)
    monkeypatch.setattr(
        background_analysis,
        "fetch_threads_posts_and_insights",
        _araise(RuntimeError("x" * 600)),
    )
    conn = make_threads_connection(
        db, user, processing_status="processing", processing_stage="fetching_posts",
    )

    await connectors.run_threads_background_analysis(user.id, conn.id, skip_profile_fetch=True)

    row = _reload(db, conn.id)
    assert row.processing_status == "error"
    assert row.processing_error is not None
    assert len(row.processing_error) == 500
    assert row.processing_error_code == "internal"


async def test_threads_replies_fetch_runs_beside_the_posts_fetch(db, user, monkeypatch):
    """Replies are fetched beside posts+insights, not after (half the refresh's wall time).

    The posts fake waits for the replies fetch to start: run one after the other,
    it times out and the refresh fails.
    """
    import asyncio

    import app.services.connectors as connectors

    replies_started = asyncio.Event()
    fresh_replies = [{"id": "r1", "text": "hi"}]

    async def _posts(*_a, **_kw):
        await asyncio.wait_for(replies_started.wait(), timeout=2)
        return FRESH_POSTS

    async def _replies(*_a, **_kw):
        replies_started.set()
        await asyncio.sleep(0.05)
        return fresh_replies, True

    _patch_threads(monkeypatch)
    monkeypatch.setattr(background_analysis, "fetch_threads_posts_and_insights", _posts)
    monkeypatch.setattr(background_analysis, "fetch_threads_replies", _replies)
    conn = make_threads_connection(
        db, user, last_posts=None, reply_permission=None,
        processing_status="processing", processing_stage="fetching_posts",
    )

    await connectors.run_threads_background_analysis(
        user.id, conn.id, skip_profile_fetch=True, skip_enrichment=True
    )

    row = _reload(db, conn.id)
    assert row.processing_status == "completed"
    assert row.processing_error is None
    assert row.last_posts == FRESH_POSTS
    assert row.last_replies == fresh_replies
    assert row.replies_fetched_count == 1
    assert row.reply_permission is True


async def test_threads_post_walk_failure_cancels_the_replies_fetch(db, user, monkeypatch):
    """A refresh that stops at the posts step stops its replies fetch too (no detached calls)."""
    import asyncio

    import app.services.connectors as connectors
    from app.services.threads_fetch import ThreadsFetchItems

    replies_cancelled = asyncio.Event()

    async def _replies(*_a, **_kw):
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            replies_cancelled.set()
            raise
        return [], True

    _patch_threads(monkeypatch, posts=ThreadsFetchItems([], source_complete=False))
    monkeypatch.setattr(background_analysis, "fetch_threads_replies", _replies)
    stored_replies = [{"id": "old", "text": "stale reply"}]
    conn = make_threads_connection(
        db, user, last_posts=PRIOR_POSTS, last_replies=stored_replies,
        replies_fetched_count=1, reply_permission=True,
        processing_status="processing", processing_stage="fetching_posts",
    )

    await connectors.run_threads_background_analysis(
        user.id, conn.id, skip_profile_fetch=True, skip_enrichment=True
    )
    await asyncio.sleep(0)

    assert replies_cancelled.is_set()
    row = _reload(db, conn.id)
    assert row.processing_error_code == "threads_posts_fetch_failed_stale"
    assert row.last_replies == stored_replies
    assert row.replies_fetched_count is None


# --------------------------------------------------------------------------- #
# Bluesky
# --------------------------------------------------------------------------- #
def _patch_bluesky(
    monkeypatch,
    *,
    profile=None,
    posts=None,
    posts_status="complete",
    replies=None,
    replies_status="complete",
):
    import app.services.bluesky.analysis as analysis
    from app.services.bluesky.feed import BlueskyFeedSnapshot, BlueskyProfileSnapshot

    async def _profile_snapshot(_actor):
        return BlueskyProfileSnapshot(profile=profile or {}, status="complete")

    async def _posts_snapshot(_actor, max_posts=100):
        return BlueskyFeedSnapshot(
            items=posts if posts is not None else [],
            status=posts_status,
            reached_end=True,
        )

    async def _replies_snapshot(_actor, max_replies=200):
        return BlueskyFeedSnapshot(
            items=replies if replies is not None else [],
            status=replies_status,
            reached_end=True,
        )

    monkeypatch.setattr(analysis, "fetch_bluesky_profile_snapshot", _profile_snapshot)
    monkeypatch.setattr(analysis, "fetch_bluesky_posts_snapshot", _posts_snapshot)
    monkeypatch.setattr(analysis, "fetch_bluesky_replies_snapshot", _replies_snapshot)
    monkeypatch.setattr(connectors_analysis, "analyze_bio_and_niches", _aret({"bio": "bsky bio"}))


async def test_bluesky_empty_fetch_with_prior_posts_preserves_and_warns(
    db, user, monkeypatch
):
    """A partial post snapshot keeps prior posts + a freshness note."""
    import app.services.bluesky.analysis as analysis

    _patch_bluesky(monkeypatch, posts=[], posts_status="partial")
    conn = make_bluesky_connection(
        db, user, last_posts=PRIOR_POSTS,
        processing_status="processing", processing_stage="fetching_posts",
    )

    await analysis.run_bluesky_background_analysis(user.id, conn.id)

    row = _reload(db, conn.id)
    assert row.last_posts == PRIOR_POSTS
    assert row.processing_status == "completed"
    assert row.processing_error is not None
    assert "kept" in row.processing_error.lower()
    assert row.processing_error_code == "bluesky_posts_partial"


async def test_bluesky_reply_permission_is_true_without_scope(db, user, monkeypatch):
    """Replies come from the public AppView, so reply_permission is always True."""
    import app.services.bluesky.analysis as analysis

    _patch_bluesky(
        monkeypatch,
        posts=[{"id": "a", "text": "orig", "is_repost": False, "is_reply": False}],
        replies=[{"id": "r", "text": "a reply"}],
    )
    conn = make_bluesky_connection(
        db, user, reply_permission=None,
        processing_status="processing", processing_stage="fetching_posts",
    )

    await analysis.run_bluesky_background_analysis(user.id, conn.id)

    row = _reload(db, conn.id)
    assert row.reply_permission is True
    assert row.replies_fetched_count == 1


async def test_bluesky_analysis_uses_originals_but_stores_full_feed(db, user, monkeypatch):
    """reposts/replies are excluded from the analysis; last_posts keeps them all."""
    import app.services.bluesky.analysis as analysis

    feed = [
        {"id": "o1", "text": "original one", "is_repost": False, "is_reply": False},
        {"id": "rp", "text": "a repost", "is_repost": True, "is_reply": False},
        {"id": "rl", "text": "a reply", "is_repost": False, "is_reply": True},
        {"id": "o2", "text": "original two", "is_repost": False, "is_reply": False},
    ]
    seen = {}

    async def _spy_analyze(posts, bio):
        seen["analyze"] = list(posts)
        return {"bio": "b"}

    _patch_bluesky(monkeypatch, posts=feed)
    monkeypatch.setattr(connectors_analysis, "analyze_bio_and_niches", _spy_analyze)

    conn = make_bluesky_connection(
        db, user, processing_status="processing", processing_stage="fetching_posts",
    )

    await analysis.run_bluesky_background_analysis(user.id, conn.id)

    originals = [feed[0], feed[3]]
    assert seen["analyze"] == originals
    row = _reload(db, conn.id)
    assert row.last_posts == feed


async def test_bluesky_scan_refresh_skips_connector_llm(
    db, user, monkeypatch
):
    """The scan refresh keeps fetched evidence but preserves voice artifacts."""
    import app.services.bluesky.analysis as analysis

    feed = [
        {"id": "o1", "text": "original", "is_repost": False, "is_reply": False}
    ]
    _patch_bluesky(monkeypatch, posts=feed)
    # Recording spies, NOT raising ones: enrich_bio_best_effort swallows any
    # exception from the LLM seam, so a raising spy can't guard this path —
    # the run would complete and the assertions below would still pass.
    forbidden_calls: list[str] = []

    async def _spy_analyze(posts, bio):
        forbidden_calls.append("llm")
        return {"bio": "MUST NOT APPEAR"}

    monkeypatch.setattr(connectors_analysis, "analyze_bio_and_niches", _spy_analyze)
    conn = make_bluesky_connection(
        db,
        user,
        enriched_bio="keep me",
        new_posts_trained=9,
        processing_status="processing",
        processing_stage="fetching_posts",
    )

    await analysis.run_bluesky_background_analysis(
        user.id,
        conn.id,
        skip_enrichment=True,
    )

    row = _reload(db, conn.id)
    assert row.processing_status == "completed"
    assert row.last_posts == feed
    assert row.enriched_bio == "keep me"
    assert row.new_posts_trained == 9
    assert forbidden_calls == []


async def test_bluesky_reply_failure_marks_the_preserved_cache_stale(
    db, user, monkeypatch
):
    import app.services.bluesky.analysis as analysis

    feed = [
        {"id": "o1", "text": "original", "is_repost": False, "is_reply": False}
    ]
    stale_replies = [{"id": "old"}]
    _patch_bluesky(monkeypatch, posts=feed, replies_status="failed")
    conn = make_bluesky_connection(
        db,
        user,
        last_replies=stale_replies,
        replies_fetched_count=1,
        processing_status="processing",
        processing_stage="fetching_posts",
    )

    await analysis.run_bluesky_background_analysis(
        user.id,
        conn.id,
        skip_enrichment=True,
    )

    row = _reload(db, conn.id)
    assert row.last_replies == stale_replies
    assert row.replies_fetched_count is None


async def test_bluesky_voice_call_holds_no_transaction(db, user, monkeypatch):
    import app.services.bluesky.analysis as analysis

    feed = [{"id": "o1", "text": "original", "is_repost": False, "is_reply": False}]
    _patch_bluesky(monkeypatch, posts=feed)
    seen = _watch_transaction(monkeypatch, analysis)
    conn = make_bluesky_connection(
        db, user, processing_status="processing", processing_stage="fetching_posts",
    )

    await analysis.run_bluesky_background_analysis(user.id, conn.id)

    assert seen["open"] is False
    row = _reload(db, conn.id)
    assert (row.processing_status, row.enriched_bio, row.last_posts) == ("completed", "enriched", feed)
    assert row.new_posts_trained is None


# --------------------------------------------------------------------------- #
def _no_client():
    """A stand-in httpx.AsyncClient that fails loudly if constructed (I92 guard)."""

    class _Boom:
        def __init__(self, *a, **kw):
            raise AssertionError("GET /me must not be issued when skip_profile_fetch=True")

    return _Boom
