"""Refresh/reconnect must not wipe last_posts on failure or silent-empty fetches."""

import uuid
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import BackgroundTasks

from app.models.social_connection import SocialConnection
from tests.factories import make_threads_connection, make_x_connection


PRIOR_POSTS = [
    {"id": "p1", "text": "old post one", "posted_at": "2026-01-01T00:00:00Z"},
    {"id": "p2", "text": "old post two", "posted_at": "2026-01-02T00:00:00Z"},
]

PRIOR_REPLIES = [
    {"id": "r1", "text": "old reply one", "timestamp": "2026-01-01T00:00:00Z"},
    {"id": "r2", "text": "old reply two", "timestamp": "2026-01-02T00:00:00Z"},
]

FRESH_POSTS = [
    {"id": "fresh", "text": "fresh post", "timestamp": "2026-07-30T00:00:00Z"},
]


def _platform_user_id() -> str:
    return f"pid-{uuid.uuid4().hex[:8]}"


@pytest.mark.asyncio
async def test_connect_threads_preserves_last_posts_on_reconnect(db, test_user):
    """Reconnecting an existing Threads account must NOT wipe last_posts
    before the background task runs. If the task later fails, the old
    posts must still be there."""
    from app.services import connectors

    pid = _platform_user_id()
    conn = make_threads_connection(
        db, test_user,
        platform_user_id=pid,
        last_posts=PRIOR_POSTS,
        processing_status="completed",
    )

    fake_token_data = {
        "access_token": "new-token",
        "expires_in": 3600,
        "profile": {
            "id": pid,
            "username": "newuser",
            "threads_profile_picture_url": "https://a.test/x.jpg",
            "threads_biography": "bio",
            "is_verified": False,
        },
    }

    bg = BackgroundTasks()
    with patch(
        "app.services.connectors.lifecycle.exchange_threads_token",
        new=AsyncMock(return_value=fake_token_data),
    ):
        # The state is the CSRF gate on the callback; mint a real one for this
        # user the way GET /accounts/threads/auth-url does.
        state = connectors.get_threads_auth_url(test_user.id)["state"]
        returned = await connectors.connect_threads(
            db, test_user.id, code="fake-code", background_tasks=bg, state=state
        )

    db.refresh(returned)
    assert returned.id == conn.id
    assert returned.last_posts == PRIOR_POSTS, (
        "last_posts must be preserved on reconnect until the background task writes fresh data"
    )
    assert returned.access_token == "new-token"
    assert returned.processing_status == "processing"


@pytest.mark.asyncio
async def test_connect_x_preserves_last_posts_on_reconnect(db, test_user):
    """Reconnecting an existing X account must NOT wipe last_posts
    before the background task runs."""
    from app.services import x_connector

    pid = _platform_user_id()
    conn = make_x_connection(
        db, test_user,
        auth_version="oauth1",          # legacy row: reconnect upgrades it in place
        platform_user_id=pid,
        refresh_token="old-secret",
        last_posts=PRIOR_POSTS,
        processing_status="completed",
    )

    fake_token_data = {
        "access_token": "new-token",
        "refresh_token": "new-refresh",
        "expires_in": 7200,
        "profile": {
            "id": pid,
            "username": "newhandle",
            "profile_image_url": "https://a.test/x.jpg",
            "verified_type": None,
            "description": "bio",
        },
    }

    bg = BackgroundTasks()
    with patch(
        "app.services.x_connector.exchange_x_token",
        new=AsyncMock(return_value=fake_token_data),
    ):
        returned = await x_connector.connect_x(
            db, test_user.id,
            code="fake-code", state="fake-state",
            background_tasks=bg,
        )

    db.refresh(returned)
    assert returned.id == conn.id
    assert returned.last_posts == PRIOR_POSTS, (
        "last_posts must be preserved on X reconnect until the background task writes fresh data"
    )
    assert returned.access_token == "new-token"
    assert returned.refresh_token == "new-refresh"
    # Reconnecting a legacy account upgrades it to OAuth 2.0 in place.
    assert returned.auth_version == "oauth2"
    assert returned.processing_status == "processing"


@pytest.mark.asyncio
@pytest.mark.parametrize("fetch_status", ["failed", "partial"])
async def test_run_x_background_analysis_preserves_posts_on_empty_fetch(
    db,
    test_user,
    fetch_status,
):
    """An incomplete empty fetch keeps prior posts and reports staleness."""
    from app.services import x_connector

    conn = make_x_connection(
        db, test_user,
        last_posts=PRIOR_POSTS,
        processing_status="processing",
        processing_stage="fetching_posts",
    )
    db.flush()

    with patch(
        "app.services.x_connector.fetch_x_profile",
        new=AsyncMock(return_value=None),
    ), patch(
        "app.services.x_connector.fetch_x_posts",
        new=AsyncMock(
            return_value=x_connector.XPostCorpus(
                status=fetch_status,
                stop_reason="transport",
            )
        ),
    ):
        await x_connector.run_x_background_analysis(test_user.id, conn.id)

    # Re-load via a fresh query because the task uses its own session.
    db.expire_all()
    refreshed = db.query(SocialConnection).filter_by(id=conn.id).first()
    assert refreshed.last_posts == PRIOR_POSTS, "prior posts must be preserved"
    assert refreshed.processing_status == "completed"
    assert refreshed.processing_error is not None
    assert "reconnect" in refreshed.processing_error.lower()
    assert refreshed.processing_error_code == "x_posts_fetch_failed_stale"


@pytest.mark.asyncio
@pytest.mark.parametrize("fetch_status", ["failed", "partial"])
@pytest.mark.parametrize("had_prior", [True, False])
async def test_x_empty_fetch_user_unavailable_says_x_hides_the_account(
    db, test_user, fetch_status, had_prior,
):
    """X answering UserUnavailable is X's verdict on the account: the copy
    names it and offers neither a retry nor a reconnect (both fail the same)."""
    from app.services import x_connector

    conn = make_x_connection(
        db, test_user,
        last_posts=PRIOR_POSTS if had_prior else None,
        processing_status="processing",
        processing_stage="fetching_posts",
    )
    db.flush()

    with patch(
        "app.services.x_connector.fetch_x_profile",
        new=AsyncMock(return_value=None),
    ), patch(
        "app.services.x_connector.fetch_x_posts",
        new=AsyncMock(
            return_value=x_connector.XPostCorpus(
                status=fetch_status,
                stop_reason="user_unavailable",
            )
        ),
    ):
        await x_connector.run_x_background_analysis(test_user.id, conn.id)

    db.expire_all()
    refreshed = db.query(SocialConnection).filter_by(id=conn.id).first()
    assert refreshed.processing_status == "completed"
    assert refreshed.last_posts == (PRIOR_POSTS if had_prior else [])
    expected = (
        "X isn't showing this account's posts publicly (it may be suspended, "
        "restricted or protected)."
    )
    if had_prior:
        expected += " Showing your last successful sync."
    assert refreshed.processing_error == expected
    assert refreshed.processing_error_code == (
        "x_user_unavailable_stale" if had_prior else "x_user_unavailable"
    )
    assert "try again" not in expected.lower()
    assert "reconnect" not in expected.lower()


@pytest.mark.asyncio
@pytest.mark.parametrize("had_prior", [True, False])
async def test_x_empty_fetch_other_failure_keeps_retry_copy(db, test_user, had_prior):
    """Any other failed empty fetch is transient: it keeps the try-again copy."""
    from app.services import x_connector

    conn = make_x_connection(
        db, test_user,
        last_posts=PRIOR_POSTS if had_prior else None,
        processing_status="processing",
        processing_stage="fetching_posts",
    )
    db.flush()

    with patch(
        "app.services.x_connector.fetch_x_profile",
        new=AsyncMock(return_value=None),
    ), patch(
        "app.services.x_connector.fetch_x_posts",
        new=AsyncMock(
            return_value=x_connector.XPostCorpus(status="failed", stop_reason="http_429")
        ),
    ):
        await x_connector.run_x_background_analysis(test_user.id, conn.id)

    db.expire_all()
    refreshed = db.query(SocialConnection).filter_by(id=conn.id).first()
    assert refreshed.last_posts == (PRIOR_POSTS if had_prior else [])
    error = refreshed.processing_error.lower()
    assert "try again in a few minutes" in error
    assert "reconnect if the issue persists" in error
    assert ("last successful sync" in error) is had_prior
    assert refreshed.processing_error_code == (
        "x_posts_fetch_failed_stale" if had_prior else "x_posts_fetch_failed_empty"
    )


async def _run_page0_unavailable(
    user_id, conn_id, *, profile, capture=None,
    status="failed", stop_reason="user_unavailable",
):
    """One X refresh whose posts walk ended empty — by default UserUnavailable on
    page 0; any other failed/partial stop too."""
    from app.services import x_connector

    with patch(
        "app.services.token_refresh.ensure_x_token_fresh",
        new=AsyncMock(return_value=True),
    ), patch(
        "app.services.x_connector.fetch_x_profile",
        new=AsyncMock(return_value=profile),
    ), patch(
        "app.services.x_connector.fetch_x_posts",
        new=AsyncMock(
            return_value=x_connector.XPostCorpus(status=status, stop_reason=stop_reason)
        ),
    ), patch(
        "app.services.x_connector.analytics_capture", new=capture or (lambda **_kw: None)
    ):
        return await x_connector.run_x_background_analysis(
            user_id, conn_id, skip_replies=True, capture_analytics=capture is not None
        )


def _x_profile(conn, tweet_count):
    return {
        "id": conn.platform_user_id,
        "username": conn.platform_username,
        "public_metrics": {"followers_count": 0, "following_count": 8, "tweet_count": tweet_count},
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "stop_reason"),
    [
        ("failed", "user_unavailable"),
        ("failed", "http_429"),
        ("failed", "missing_key"),
        ("failed", "schema_drift"),
        ("partial", "page_cap"),
    ],
    ids=["user_unavailable", "http_error", "missing_key", "schema_drift", "partial"],
)
async def test_never_posted_x_account_is_no_user_unavailable(
    db, test_user, status, stop_reason
):
    """X answers an empty timeline with page-0 UserUnavailable, and a
    provider error on an account with no posts is no failure either: when this
    refresh's /2/users says 0 posts and none are stored, the empty walk is the
    account's true state — no "may be suspended" or "could not fetch… reconnect"
    issue, and no failure for the callers."""
    conn = make_x_connection(
        db, test_user,
        last_posts=None,
        tweet_count=None,
        processing_status="processing",
        processing_error="X isn't showing this account's posts publicly.",
        processing_error_code="x_user_unavailable",
    )
    db.flush()
    events = []

    result = await _run_page0_unavailable(
        test_user.id, conn.id, profile=_x_profile(conn, 0),
        capture=lambda **kw: events.append(kw),
        status=status, stop_reason=stop_reason,
    )

    db.expire_all()
    refreshed = db.query(SocialConnection).filter_by(id=conn.id).first()
    assert refreshed.last_posts == []
    assert refreshed.processing_status == "completed"
    assert refreshed.processing_error is None
    assert refreshed.processing_error_code is None
    assert result["posts_status"] == "fresh_empty"
    assert result["posts_stop_reason"] is None
    assert [e["event"] for e in events] == [
        "connection_analysis_started", "connection_analysis_completed",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("profile_count", "stored_count", "had_prior", "code"),
    [
        (None, 0, False, "x_user_unavailable"),  # X gave no count: unknown, not new
        (12, 0, False, "x_user_unavailable"),  # the account has posts X is hiding
        (0, 0, True, "x_user_unavailable_stale"),  # deleted everything: stored posts
        ("no_profile", 0, False, "x_user_unavailable"),  # a stored 0 may predate posts
    ],
    ids=["count_unknown", "count_positive", "stored_posts", "profile_not_fresh"],
)
async def test_other_page0_unavailable_walks_keep_x_user_unavailable(
    db, test_user, profile_count, stored_count, had_prior, code
):
    conn = make_x_connection(
        db, test_user,
        last_posts=PRIOR_POSTS if had_prior else None,
        tweet_count=stored_count,
        processing_status="processing",
    )
    db.flush()
    profile = None if profile_count == "no_profile" else _x_profile(conn, profile_count)

    result = await _run_page0_unavailable(test_user.id, conn.id, profile=profile)

    db.expire_all()
    refreshed = db.query(SocialConnection).filter_by(id=conn.id).first()
    assert refreshed.processing_error_code == code
    assert refreshed.last_posts == (PRIOR_POSTS if had_prior else [])
    assert result["posts_status"] == "failed"
    assert result["posts_stop_reason"] == "user_unavailable"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("profile_count", "stored_count", "had_prior", "code"),
    [
        (None, 0, False, "x_posts_fetch_failed_empty"),  # unknown count, not new
        (1, 0, False, "x_posts_fetch_failed_empty"),  # the account has posts
        (0, 0, True, "x_posts_fetch_failed_stale"),  # deleted everything: stored posts
        ("no_profile", 0, False, "x_posts_fetch_failed_empty"),  # a stored 0 may predate posts
    ],
    ids=["count_unknown", "count_positive", "stored_posts", "profile_not_fresh"],
)
async def test_other_empty_fetch_failures_keep_x_posts_fetch_failed(
    db, test_user, profile_count, stored_count, had_prior, code
):
    """A provider error on an account that may have posts stays a fetch failure."""
    conn = make_x_connection(
        db, test_user,
        last_posts=PRIOR_POSTS if had_prior else None,
        tweet_count=stored_count,
        processing_status="processing",
    )
    db.flush()
    profile = None if profile_count == "no_profile" else _x_profile(conn, profile_count)

    result = await _run_page0_unavailable(
        test_user.id, conn.id, profile=profile, stop_reason="http_429"
    )

    db.expire_all()
    refreshed = db.query(SocialConnection).filter_by(id=conn.id).first()
    assert refreshed.processing_error_code == code
    assert refreshed.last_posts == (PRIOR_POSTS if had_prior else [])
    assert result["posts_status"] == "failed"
    assert result["posts_stop_reason"] == "http_429"


@pytest.mark.asyncio
async def test_run_x_background_analysis_accepts_empty_fetch_without_prior_posts(db, test_user):
    """If the connection has no prior posts and fetch returns [], accept
    the empty list as the genuine state of the account (no error)."""
    from app.services import x_connector

    conn = make_x_connection(
        db, test_user,
        last_posts=None,
        processing_status="processing",
        processing_stage="fetching_posts",
    )
    db.flush()

    with patch(
        "app.services.x_connector.fetch_x_profile",
        new=AsyncMock(return_value=None),
    ), patch(
        "app.services.x_connector.fetch_x_posts",
        new=AsyncMock(return_value=[]),
    ):
        await x_connector.run_x_background_analysis(test_user.id, conn.id)

    db.expire_all()
    refreshed = db.query(SocialConnection).filter_by(id=conn.id).first()
    assert refreshed.last_posts == []
    assert refreshed.processing_status == "completed"
    assert refreshed.processing_error is None
    assert refreshed.processing_error_code is None


@pytest.mark.asyncio
async def test_x_refresh_returns_fresh_authenticated_protected_state(db, test_user):
    """Shield can trust same-refresh privacy over a cached outsider report."""
    from app.services import x_connector

    conn = make_x_connection(
        db,
        test_user,
        processing_status="processing",
    )
    db.flush()
    profile = {
        "id": conn.platform_user_id,
        "username": conn.platform_username,
        "protected": True,
        "public_metrics": {
            "followers_count": 10,
            "following_count": 5,
            "tweet_count": 0,
        },
    }

    with patch(
        "app.services.token_refresh.ensure_x_token_fresh",
        new=AsyncMock(return_value=True),
    ), patch(
        "app.services.x_connector.fetch_x_profile",
        new=AsyncMock(return_value=profile),
    ), patch(
        "app.services.x_connector.fetch_x_posts",
        new=AsyncMock(return_value=x_connector.XPostCorpus(status="fresh_empty")),
    ):
        result = await x_connector.run_x_background_analysis(
            test_user.id,
            conn.id,
            skip_replies=True,
            skip_enrichment=True,
        )

    assert result["profile_status"] == "fresh"
    assert result["profile_protected"] is True


@pytest.mark.asyncio
async def test_run_x_background_analysis_never_trains_the_voice(db, test_user):
    """The X refresh is profile + posts + replies; the voice is the archive's.

    `run_x_background_analysis` survives only for the scans and the admin
    refetch-all. Its bio-rewrite and embedding stages are gone: X's voice is
    rebuilt from `x_imported_posts` by `x_data.voice`, so this runner must not
    spend an LLM or embedding call even when no caller asks it to skip.
    """
    from app.services import x_connector

    posts = [
        {
            "id": "fresh",
            "text": "fresh post",
            "timestamp": "2026-07-20T00:00:00Z",
        }
    ]
    conn = make_x_connection(
        db,
        test_user,
        enriched_bio="keep me",
        processing_status="processing",
        processing_stage="fetching_posts",
    )
    db.flush()

    with patch(
        "app.services.token_refresh.ensure_x_token_fresh",
        new=AsyncMock(return_value=None),
    ), patch(
        "app.services.x_connector.fetch_x_profile",
        new=AsyncMock(return_value=None),
    ), patch(
        "app.services.x_connector.fetch_x_posts",
        new=AsyncMock(return_value=posts),
    ), patch(
        "app.services.x_connector.fetch_x_replies",
        new=AsyncMock(return_value=[]),
    ), patch(
        "app.services.connectors.analysis.analyze_bio_and_niches",
        new=AsyncMock(side_effect=AssertionError("connector LLM must not run")),
    ) as analyze:
        await x_connector.run_x_background_analysis(test_user.id, conn.id)

    analyze.assert_not_awaited()
    db.expire_all()
    refreshed = db.query(SocialConnection).filter_by(id=conn.id).first()
    assert refreshed.processing_status == "completed"
    assert refreshed.last_posts == posts
    assert refreshed.enriched_bio == "keep me"


@pytest.mark.asyncio
async def test_x_scan_refresh_skips_connector_llm_and_embeddings(db, test_user):
    """Shadowban Recovery refreshes evidence without unrelated voice-profile spend."""
    from app.services import x_connector

    posts = [
        {
            "id": "fresh",
            "text": "fresh post",
            "timestamp": "2026-07-20T00:00:00Z",
        }
    ]
    conn = make_x_connection(
        db,
        test_user,
        enriched_bio="keep me",
        new_posts_trained=5,
        processing_status="processing",
        processing_stage="fetching_posts",
    )
    db.flush()

    with patch(
        "app.services.token_refresh.ensure_x_token_fresh",
        new=AsyncMock(return_value=False),
    ), patch(
        "app.services.x_connector.fetch_x_posts",
        new=AsyncMock(return_value=posts),
    ), patch(
        "app.services.connectors.analysis.analyze_bio_and_niches",
        new=AsyncMock(side_effect=AssertionError("connector LLM must not run")),
    ) as analyze:
        await x_connector.run_x_background_analysis(
            test_user.id,
            conn.id,
            skip_replies=True,
            skip_enrichment=True,
        )

    analyze.assert_not_awaited()
    db.expire_all()
    refreshed = db.query(SocialConnection).filter_by(id=conn.id).first()
    assert refreshed.processing_status == "completed"
    assert refreshed.last_posts == posts
    assert refreshed.enriched_bio == "keep me"
    assert refreshed.new_posts_trained == 5


@pytest.mark.asyncio
async def test_nonempty_partial_x_fetch_never_replaces_durable_posts(db, test_user):
    """Fresh partial rows may score this scan but cannot become the fallback."""
    from app.services import x_connector

    partial_posts = [{
        "id": "fresh-partial",
        "text": "fresh but incomplete",
        "timestamp": "2026-07-30T00:00:00Z",
    }]
    conn = make_x_connection(
        db,
        test_user,
        last_posts=PRIOR_POSTS,
        processing_status="processing",
    )
    db.flush()

    with patch(
        "app.services.x_connector.fetch_x_posts",
        new=AsyncMock(return_value=x_connector.XPostCorpus(
            partial_posts,
            status="partial",
            stop_reason="transport",
        )),
    ):
        result = await x_connector.run_x_background_analysis(
            test_user.id,
            conn.id,
            skip_profile_fetch=True,
            skip_replies=True,
            skip_enrichment=True,
        )

    assert result["posts_status"] == "partial"
    assert result["posts"] == partial_posts
    db.expire_all()
    refreshed = db.query(SocialConnection).filter_by(id=conn.id).first()
    assert refreshed.last_posts == PRIOR_POSTS
    assert refreshed.processing_error is not None
    assert "complete sync" in refreshed.processing_error.lower()
    assert refreshed.processing_error_code == "x_posts_partial"


@pytest.mark.asyncio
@pytest.mark.parametrize("stop_reason", ["user_unavailable", "transport"])
async def test_nonempty_partial_x_fetch_copy_by_stop_reason(db, test_user, stop_reason):
    """X going UserUnavailable partway is X hiding the account: a retry answers
    the same, so the copy names it with no try-again. Other partial walks keep
    the try-again copy. Either way the durable corpus stays."""
    from app.services import x_connector

    conn = make_x_connection(
        db, test_user, last_posts=PRIOR_POSTS, processing_status="processing",
    )
    db.flush()

    with patch(
        "app.services.x_connector.fetch_x_posts",
        new=AsyncMock(return_value=x_connector.XPostCorpus(
            list(FRESH_POSTS), status="partial", stop_reason=stop_reason,
        )),
    ):
        await x_connector.run_x_background_analysis(
            test_user.id, conn.id,
            skip_profile_fetch=True, skip_replies=True, skip_enrichment=True,
        )

    db.expire_all()
    refreshed = db.query(SocialConnection).filter_by(id=conn.id).first()
    assert refreshed.last_posts == PRIOR_POSTS
    if stop_reason == "user_unavailable":
        assert refreshed.processing_error == (
            "X stopped showing this account's posts partway (it may be "
            "suspended, restricted or protected). Connector Insights updates "
            "only after a complete sync."
        )
        assert "try again" not in refreshed.processing_error.lower()
        assert refreshed.processing_error_code == "x_posts_partial_user_unavailable"
    else:
        assert refreshed.processing_error == (
            "X returned only part of your posts. Connector Insights updates "
            "only after a complete sync; try again in a few minutes."
        )
        assert refreshed.processing_error_code == "x_posts_partial"


async def _run_x_reply_refresh(user_id, connection_id, reply_mock: AsyncMock) -> None:
    """Connect / manual-refresh path with posts healthy and the reply fetch stubbed."""
    from app.services import x_connector

    with patch(
        "app.services.x_connector.fetch_x_posts",
        new=AsyncMock(return_value=FRESH_POSTS),
    ), patch("app.services.x_connector.fetch_x_replies", new=reply_mock):
        await x_connector.run_x_background_analysis(
            user_id,
            connection_id,
            skip_profile_fetch=True,
            skip_enrichment=True,
        )


@pytest.mark.asyncio
async def test_failed_x_reply_fetch_preserves_cached_replies(db, test_user):
    """A provider failure is not "this account has no replies" — keep the cache."""
    from app.services import x_connector

    conn = make_x_connection(
        db, test_user,
        last_posts=PRIOR_POSTS,
        last_replies=PRIOR_REPLIES,
        replies_fetched_count=7,
        processing_status="processing",
    )
    db.flush()

    await _run_x_reply_refresh(
        test_user.id, conn.id,
        AsyncMock(return_value=x_connector.XReplyCorpus(
            status="failed", stop_reason="http_429",
        )),
    )

    db.expire_all()
    refreshed = db.query(SocialConnection).filter_by(id=conn.id).first()
    assert refreshed.last_replies == PRIOR_REPLIES, "cached replies must survive a failed fetch"
    assert refreshed.replies_fetched_count is None, "an unrefreshed count is unknown, not zero"
    assert refreshed.processing_status == "completed"
    assert "replies" in (refreshed.processing_error or "").lower()
    assert refreshed.processing_error_code == "x_replies_stale"


@pytest.mark.asyncio
async def test_partial_x_reply_fetch_never_replaces_the_cache(db, test_user):
    """A mid-walk break returns real but truncated rows — not a corpus to store."""
    from app.services import x_connector

    conn = make_x_connection(
        db, test_user,
        last_posts=PRIOR_POSTS,
        last_replies=PRIOR_REPLIES,
        replies_fetched_count=7,
        processing_status="processing",
    )
    db.flush()

    await _run_x_reply_refresh(
        test_user.id, conn.id,
        AsyncMock(return_value=x_connector.XReplyCorpus(
            [{"id": "r-fresh", "text": "truncated", "timestamp": "2026-07-30T00:00:00Z"}],
            status="partial",
            stop_reason="transport",
        )),
    )

    db.expire_all()
    refreshed = db.query(SocialConnection).filter_by(id=conn.id).first()
    assert refreshed.last_replies == PRIOR_REPLIES
    assert refreshed.replies_fetched_count is None


@pytest.mark.asyncio
@pytest.mark.parametrize("corpus_kind", ["plain_list", "complete_corpus"])
async def test_authoritative_empty_x_reply_fetch_clears_the_cache(db, test_user, corpus_kind):
    """A genuine non-replier still clears the cache, as before the freshness flag."""
    from app.services import x_connector

    conn = make_x_connection(
        db, test_user,
        last_posts=PRIOR_POSTS,
        last_replies=PRIOR_REPLIES,
        replies_fetched_count=7,
        processing_status="processing",
    )
    db.flush()
    empty = [] if corpus_kind == "plain_list" else x_connector.XReplyCorpus(status="complete")

    await _run_x_reply_refresh(test_user.id, conn.id, AsyncMock(return_value=empty))

    db.expire_all()
    refreshed = db.query(SocialConnection).filter_by(id=conn.id).first()
    assert refreshed.last_replies == []
    assert refreshed.replies_fetched_count == 0
    assert refreshed.processing_error is None


@pytest.mark.asyncio
async def test_x_reply_fetch_exception_marks_count_unknown(db, test_user):
    """The raise path already kept the cache; the pre-set count=0 must not ship."""
    conn = make_x_connection(
        db, test_user,
        last_posts=PRIOR_POSTS,
        last_replies=PRIOR_REPLIES,
        replies_fetched_count=7,
        processing_status="processing",
    )
    db.flush()

    await _run_x_reply_refresh(
        test_user.id, conn.id,
        AsyncMock(side_effect=RuntimeError("provider exploded")),
    )

    db.expire_all()
    refreshed = db.query(SocialConnection).filter_by(id=conn.id).first()
    assert refreshed.last_replies == PRIOR_REPLIES
    assert refreshed.replies_fetched_count is None
    assert refreshed.processing_status == "completed"
    assert "replies" in (refreshed.processing_error or "").lower()
    assert refreshed.processing_error_code == "x_replies_stale"


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["failed_corpus", "raise"])
async def test_a_first_connect_does_not_warn_about_replies_it_never_had(
    db, test_user, failure,
):
    """"Showing your last synced ones" is a lie when there are none.

    A first connect has no cached corpus to fall back on, so a failed read has
    nothing to warn the user about — and one of its causes, an unset
    provider key, is an operator problem the account holder cannot act on. The
    card must still read `connected`; ConnectorCard derives `stale` from any
    `processing_error`, which is what turned an unconfigured key into a warning
    badge on every X connect. The cache-preserving behaviour above is untouched —
    this gates only the copy.
    """
    from app.services import x_connector

    conn = make_x_connection(
        db, test_user,
        last_posts=PRIOR_POSTS,
        last_replies=None,
        processing_status="processing",
    )
    db.flush()

    reply_mock = (
        AsyncMock(side_effect=RuntimeError("provider exploded"))
        if failure == "raise"
        else AsyncMock(return_value=x_connector.XReplyCorpus(
            status="failed", stop_reason="missing_key",
        ))
    )
    await _run_x_reply_refresh(test_user.id, conn.id, reply_mock)

    db.expire_all()
    refreshed = db.query(SocialConnection).filter_by(id=conn.id).first()
    assert refreshed.processing_status == "completed"
    assert refreshed.processing_error is None
    assert refreshed.replies_fetched_count is None


@pytest.mark.asyncio
async def test_run_threads_background_analysis_preserves_posts_on_empty_fetch(db, test_user):
    """An incomplete empty fetch preserves prior posts and reports staleness."""
    from app.services import connectors
    from app.services.threads_fetch import ThreadsFetchItems

    conn = make_threads_connection(
        db, test_user,
        last_posts=PRIOR_POSTS,
        processing_status="processing",
        processing_stage="fetching_posts",
    )
    db.flush()

    with patch(
        "app.services.connectors.background_analysis.fetch_threads_followers_count",
        # Zero is a valid fresh count; this test isolates empty-post semantics.
        new=AsyncMock(return_value=0),
    ), patch(
        "app.services.connectors.background_analysis.fetch_threads_posts_and_insights",
        new=AsyncMock(return_value=ThreadsFetchItems([], source_complete=False)),
    ), patch(
        # The replies fetch starts beside the posts fetch (and is cancelled when
        # the posts walk fails); it is a fetch seam, not the profile call below.
        "app.services.connectors.background_analysis.fetch_threads_replies",
        new=AsyncMock(return_value=([], True)),
    ), patch("httpx.AsyncClient") as client_cls:
        # skip_profile_fetch is the production opt-out connect_threads uses; with
        # it there must be no live HTTP left in this path at all.
        await connectors.run_threads_background_analysis(
            test_user.id, conn.id, skip_profile_fetch=True
        )

    assert client_cls.call_count == 0, "no live HTTP client may be constructed on this path"

    db.expire_all()
    refreshed = db.query(SocialConnection).filter_by(id=conn.id).first()
    assert refreshed.last_posts == PRIOR_POSTS, "prior posts must be preserved"
    assert refreshed.processing_status == "completed"
    assert refreshed.processing_error is not None
    assert "last successful sync" in refreshed.processing_error.lower()
    assert refreshed.processing_error_code == "threads_posts_fetch_failed_stale"


@pytest.mark.asyncio
async def test_run_threads_background_analysis_accepts_empty_fetch_without_prior_posts(db, test_user):
    """If the Threads connection has no prior posts and fetch returns [],
    accept the empty list as the genuine state of the account (no error)."""
    from app.services import connectors

    conn = make_threads_connection(
        db, test_user,
        last_posts=None,
        processing_status="processing",
        processing_stage="fetching_posts",
    )
    db.flush()

    with patch(
        "app.services.connectors.background_analysis.fetch_threads_followers_count",
        # Zero is a valid fresh count; this test isolates empty-post semantics.
        new=AsyncMock(return_value=0),
    ), patch(
        "app.services.connectors.background_analysis.fetch_threads_posts_and_insights",
        new=AsyncMock(return_value=[]),
    ), patch(
        "app.services.connectors.background_analysis.fetch_threads_replies",
        new=AsyncMock(return_value=([], True)),
    ), patch("httpx.AsyncClient") as client_cls:
        await connectors.run_threads_background_analysis(
            test_user.id, conn.id, skip_profile_fetch=True
        )

    assert client_cls.call_count == 0, "no live HTTP client may be constructed on this path"

    db.expire_all()
    refreshed = db.query(SocialConnection).filter_by(id=conn.id).first()
    assert refreshed.last_posts == []
    assert refreshed.processing_status == "completed"
    assert refreshed.processing_error is None
    assert refreshed.processing_error_code is None
