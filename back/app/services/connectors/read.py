"""DB-backed connection reads: detail pages and the list projection."""

from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.orm import Session, load_only

from app.models.social_connection import SocialConnection


async def get_threads_detail(db: Session, user_id: UUID) -> dict:
    """Get Threads connection with live profile insights."""
    connection = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.user_id == user_id,
            SocialConnection.platform == "threads",
        )
        .first()
    )
    if not connection:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No Threads connection found",
        )

    profile_insights: dict = {
        "followers_count": connection.followers_count or 0,
        "views": 0,
        "likes": 0,
        "replies": 0,
        "reposts": 0,
        "quotes": 0,
        "shares": 0,
    }
    if connection.last_posts:
        for p in connection.last_posts:
            if p.get("is_repost"):
                continue
            profile_insights["views"] += p.get("views", 0)
            profile_insights["likes"] += p.get("likes", 0)
            profile_insights["replies"] += p.get("replies", 0)
            profile_insights["reposts"] += p.get("reposts", 0)
            profile_insights["quotes"] += p.get("quotes", 0)
            # Threads exposes `shares` only at per-post level — sum here.
            profile_insights["shares"] += p.get("shares", 0)

    return {
        "connection": connection,
        "profile_insights": profile_insights,
    }


async def get_connection_detail(
    db: Session, user_id: UUID | None, connection_id: UUID
) -> dict:
    """Get a specific connection by ID with live profile insights.

    When user_id is None (a caller that checked access itself), ownership is not enforced.
    """
    query = db.query(SocialConnection).filter(SocialConnection.id == connection_id)
    if user_id is not None:
        query = query.filter(SocialConnection.user_id == user_id)
    connection = query.first()
    if not connection:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Connection not found",
        )

    # Aggregate post-level engagement from stored last_posts; read profile-level
    # counts (followers etc.) from the columns persisted on the last refresh.
    # No live API call here — the detail page must not re-bill the platform on
    # every view (counts are kept fresh by connect / analyzer / manual refresh).
    profile_insights: dict | None = None
    if connection.platform == "threads":
        profile_insights = {
            "followers_count": connection.followers_count or 0,
            "views": 0,
            "likes": 0,
            "replies": 0,
            "reposts": 0,
            "quotes": 0,
            "shares": 0,
        }
        if connection.last_posts:
            for p in connection.last_posts:
                if p.get("is_repost"):
                    continue
                profile_insights["views"] += p.get("views", 0)
                profile_insights["likes"] += p.get("likes", 0)
                profile_insights["replies"] += p.get("replies", 0)
                profile_insights["reposts"] += p.get("reposts", 0)
                profile_insights["quotes"] += p.get("quotes", 0)
                # Threads exposes `shares` only at per-post level — sum here.
                profile_insights["shares"] += p.get("shares", 0)

    elif connection.platform == "x":
        profile_insights = {
            "followers_count": connection.followers_count or 0,
            "following_count": connection.following_count or 0,
            "tweet_count": connection.tweet_count or 0,
            "views": 0,
            "likes": 0,
            "replies": 0,
            "reposts": 0,
            "quotes": 0,
        }
        if connection.last_posts:
            for p in connection.last_posts:
                if p.get("is_repost"):
                    continue
                profile_insights["views"] += p.get("views", 0)
                profile_insights["likes"] += p.get("likes", 0)
                profile_insights["replies"] += p.get("replies", 0)
                profile_insights["reposts"] += p.get("reposts", 0)
                profile_insights["quotes"] += p.get("quotes", 0)

    elif connection.platform == "bluesky":
        profile_insights = {
            "followers_count": connection.followers_count or 0,
            "following_count": connection.following_count or 0,
            "posts_count": connection.tweet_count or 0,
            "views": 0,
            "likes": 0,
            "replies": 0,
            "reposts": 0,
            "quotes": 0,
        }
        if connection.last_posts:
            for p in connection.last_posts:
                if p.get("is_repost"):
                    continue
                profile_insights["likes"] += p.get("likes", 0)
                profile_insights["replies"] += p.get("replies", 0)
                profile_insights["reposts"] += p.get("reposts", 0)
                profile_insights["quotes"] += p.get("quotes", 0)

    else:
        # Any other network the channel refresh reads (Instagram, Facebook
        # Pages): every profile count it stored — what a
        # network does not give (a Page's following and posts) stays None.
        from app.services.networks.registry import supports

        if connection.platform == "tiktok":
            import json

            meta = json.loads(connection.platform_auth_meta or "{}")
            profile_insights = {
                "followers_count": connection.followers_count,
                "following_count": connection.following_count,
                "posts_count": connection.tweet_count,
                "total_likes": meta.get("likes_count"),
                "profile_url": meta.get("profile_deep_link"),
                # The profile's web page (user.info.profile), for the account page's link.
                "profile_web_url": meta.get("profile_web_link"),
            }
        elif supports(connection.platform, "archive"):
            profile_insights = {
                "followers_count": connection.followers_count or 0,
                "following_count": connection.following_count,
                "posts_count": connection.tweet_count,
            }

    return {
        "connection": connection,
        "profile_insights": profile_insights,
        "token_status": connection.token_status or "valid",
    }


def connections_for_list(db: Session, user_id: UUID, *, include_paused: bool = False) -> list[SocialConnection]:
    """Synchronous core of :func:`get_user_connections_for_list`.

    Split out so blocking-IO endpoints declared ``def`` (which FastAPI runs on the
    threadpool) can reuse the same projection — ``GET /api/home/attention`` does.
    An ``async`` accessor cannot be awaited from one, and awaiting is pointless
    anyway: the body is synchronous SQLAlchemy either way.

    List-endpoint accessor: only the columns ``ConnectorListItem`` needs.

    The full entity carries ``last_posts`` + ``last_replies`` (~850 KB per X
    connection) and three ``EncryptedText`` columns that cost a Fernet decrypt
    each — all fetched, JSON-decoded and thrown away on every ``/api/accounts``,
    which nearly every protected page hits on mount and the accounts page polls
    at 1 Hz while a connection is training.

    Named ``_for_list`` rather than replacing the old generic
    ``get_user_connections``, which this supersedes and which was deleted with it:
    a generically named function that silently partial-loads is a trap for the
    next caller. If some future caller genuinely needs whole entities, give it its
    own explicitly-named accessor rather than widening this one. No ``raiseload``
    (a column missed here must still lazy-load, never raise) and no ``order_by``
    (row order stays whatever the unordered query already produced).

    Extend the list when the list item starts reading another attribute. In
    particular ``created_at`` must stay: ``suspended_connection_ids`` derives the
    connect order from it in Python, so dropping it turns that into one lazy
    SELECT per row.
    """
    rows = (
        db.query(SocialConnection)
        .options(load_only(
            SocialConnection.id, SocialConnection.platform, SocialConnection.platform_user_id,
            SocialConnection.platform_username, SocialConnection.platform_display_name,
            SocialConnection.platform_avatar_url, SocialConnection.verified_type,
            SocialConnection.bio, SocialConnection.processing_status,
            SocialConnection.processing_error, SocialConnection.processing_error_code,
            SocialConnection.processing_stage,
            SocialConnection.posts_fetched_count, SocialConnection.replies_fetched_count,
            SocialConnection.new_posts_trained, SocialConnection.created_at,
            # Read by ``suspended_connection_ids`` with the rows passed in.
            SocialConnection.paused_at,
            SocialConnection.updated_at,
            SocialConnection.token_status, SocialConnection.auth_version,
            SocialConnection.reply_permission, SocialConnection.is_plan_paused,
            SocialConnection.granted_scopes,
            # Dashboard-home only: the "Connected accounts" card shows the
            # cached audience size. Cheap integers, and leaving them out cost
            # one lazy SELECT per connection on the app's hottest read.
            SocialConnection.followers_count, SocialConnection.following_count,
            # Dashboard-home only: per-account auto-run state for the coverage
            # list. A boolean and a timestamp.
            SocialConnection.audit_auto_enabled, SocialConnection.audit_auto_next_run_at,
        ))
        .filter(SocialConnection.user_id == user_id)
        .all()
    )
    if include_paused:
        return rows
    # A channel paused until paid for shows only on Settings → Channels:
    # everywhere else it does not exist.
    from app.services.plan_limits import paused_connection_ids

    paused = paused_connection_ids(db, user_id)
    return [c for c in rows if c.id not in paused] if paused else rows


async def get_user_connections_for_list(
    db: Session, user_id: UUID, *, include_paused: bool = False
) -> list[SocialConnection]:
    """Async façade over :func:`connections_for_list` for ``async def`` routes."""
    return connections_for_list(db, user_id, include_paused=include_paused)
