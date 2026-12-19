"""`get_my_posts` search mode against the real DB.

Search runs the MCP ``search_posts`` body with the read-only Studio principal
(``account_data.run_op``), so each hit carries its date and counts — what
"which of my posts about X did best" is answered from. The ``db`` fixture
re-points ``SessionLocal`` at the test's transaction; nothing calls a model.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.agents.tools.account_data import TOP_TEXT
from app.agents.tools.historical_posts_tools import get_my_posts_impl
from tests.factories import make_bluesky_connection, make_user, make_x_connection
from tests.factories.x_archive import make_x_imported_post

NOW = datetime.now(timezone.utc)


def _state(user, conn, **kw):
    return {
        "_session_id": None, "_user_id": str(user.id), "social_connection_id": str(conn.id),
        "social_connection_platform": conn.platform, **kw,
    }


def _post(db, user, conn, text, days_ago, **counts):
    # A permalink makes it a real fetched row, not a stub without counts.
    return make_x_imported_post(
        db, user, conn, text=text, posted_at=NOW - timedelta(days=days_ago),
        permalink=f"https://example.test/{text[:12].replace(' ', '-')}", **counts,
    )


async def test_search_returns_matches_with_dates_and_counts(db, user):
    conn = make_x_connection(db, user)
    _post(db, user, conn, "pricing page teardown", 3, likes=40, replies=5, reposts=4, quotes=1, views=900)
    _post(db, user, conn, "why our pricing changed " + "word " * 80, 10, likes=7, replies=1, reposts=0,
          quotes=0, views=300)
    _post(db, user, conn, "a post about onboarding", 1, likes=99, replies=9, reposts=9, quotes=9, views=5000)
    peer = make_user(db)
    _post(db, peer, make_x_connection(db, peer), "peer pricing secret", 2, likes=1)

    result = await get_my_posts_impl(_state(user, conn), "search", query="pricing")

    assert result["success"] is True and result["count"] == 2
    by_text = {p["post_text"][:12]: p for p in result["posts"]}
    best = by_text["pricing page"]
    assert best["posted_at"][:10] == (NOW - timedelta(days=3)).date().isoformat()
    assert (best["likes"], best["replies"], best["reposts"], best["quotes"], best["views"]) == (40, 5, 4, 1, 900)
    assert best["engagement"] == 50 and best["metrics_available"] is True
    assert by_text["why our pric"]["engagement"] == 8
    assert all(len(p["post_text"]) <= TOP_TEXT for p in result["posts"])
    assert result["metrics_available"] is True
    assert "onboarding" not in str(result) and "secret" not in str(result)


async def test_bluesky_search_hits_carry_no_views(db, user):
    conn = make_bluesky_connection(db, user)
    _post(db, user, conn, "pricing thread", 2, likes=6, replies=2, reposts=1, quotes=0, views=0)

    result = await get_my_posts_impl(_state(user, conn), "search", query="pricing")

    [post] = result["posts"]
    assert "views" not in post and post["likes"] == 6 and post["engagement"] == 9


async def test_search_refuses_another_users_connection(db, user, second_user):
    victim = make_x_connection(db, second_user)
    _post(db, second_user, victim, "private pricing notes", 2, likes=3)

    result = await get_my_posts_impl(_state(user, victim), "search", query="pricing")

    assert result["success"] is False and result.get("code")
    assert "private" not in str(result)
