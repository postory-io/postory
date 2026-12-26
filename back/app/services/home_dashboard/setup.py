"""The start page band's facts, ``GET /api/home/setup``.

Each is read from the rows that prove it, through the checks their own
features already gate on: the voice is the writers' ``voice_profile.voice_ready``
gate (the user's own profile, or ``VOICE_MIN_POSTS`` posts), the AI app and the first post
are the onboarding journey's ``connect_ai`` and ``first_post``. The Studio
facts say which of its uses this user already made, so the band stops
suggesting them: a chat post on the calendar, a link read in a chat, an image
made in a chat.
"""

from sqlalchemy import or_, text
from sqlalchemy.orm import Session

from app.models.element import Element
from app.models.image_generation import ImageGeneration
from app.models.mcp_oauth import McpOAuthGrant
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.models.video_generation import VideoGeneration
from app.schemas.home import HomeSetupRead, SetupClient
from app.services.networks.registry import platforms, platforms_with
from app.services.onboarding import connect_ai_via, first_post_done
from app.services.plan_limits import paused_connection_ids
from app.services.videos.catalog.registry import CHANGER_BY_MODEL, UPSCALER_BY_MODEL
from app.services.voice_profile import voice_ready as has_voice

#: The networks the card's first step counts: every network of the registry.
SETUP_PLATFORMS = platforms()
#: The ones Postory reads posts from, so a voice can be learned (LinkedIn: none).
VOICE_PLATFORMS = platforms_with("archive")

#: The write provenances of a post the Studio made (``Post.created_via``).
STUDIO_VIA = ("chat", "session")

# Only known registration tags and landing routes can select a setup path.
# No attribution strings or client credentials are sent to the browser.
SETUP_CLIENTS: dict[str, SetupClient] = {
    "integration-n8n": "n8n", "/integrations/n8n": "n8n", "n8n": "n8n",
    "social-media-api": "api", "/features/social-media-api": "api", "api": "api",
    "/docs/api/quickstart": "api", "/docs/api/authentication": "api",
    "mcp": "chatgpt", "/features/mcp": "chatgpt",
    "chatgpt": "chatgpt", "chatgpt-connect": "chatgpt", "chatgpt-web": "chatgpt",
    "claude": "claude", "claude-connect": "claude", "claude-web": "claude",
    "codex": "codex", "codex-cli": "codex", "make": "make", "zapier": "zapier",
}


def setup_client(user: User) -> SetupClient | None:
    source = SETUP_CLIENTS.get(user.signup_source or "")
    if source:
        return source
    first = (user.attribution or {}).get("ft")
    path = first.get("path") if isinstance(first, dict) else None
    return SETUP_CLIENTS.get(path.rstrip("/")) if isinstance(path, str) else None


def signup_method(user: User) -> str:
    """How the account was made: a password, or only a Google or X sign-in."""
    if user.password_hash:
        return "email"
    if user.google_id:
        return "google"
    return "x" if user.x_user_id else "email"


def studio_scheduled(db: Session, user: User) -> bool:
    """A post the Studio made, or scheduled, has a schedule."""
    return db.query(
        db.query(ScheduledPost.id)
        .join(Post, Post.id == ScheduledPost.post_id)
        .filter(
            ScheduledPost.user_id == user.id,
            or_(Post.created_via.in_(STUDIO_VIA), ScheduledPost.created_via.in_(STUDIO_VIA)),
        )
        .exists()
    ).scalar()


def studio_link_used(db: Session, user: User) -> bool:
    """A Studio chat read a link (its state keeps ``_parsed_url``, link_tools/extract.py).

    The ADK owns the ``sessions`` table (no migration makes it): a database that
    never served a chat has none, and the answer is False.
    """
    from app.services.adk_session import APP_NAME

    if not db.execute(text("SELECT to_regclass('public.sessions')")).scalar():
        return False
    return (
        db.execute(
            text(
                "SELECT 1 FROM sessions WHERE app_name = :app AND user_id = :uid "
                "AND state -> '_parsed_url' IS NOT NULL LIMIT 1"
            ),
            {"app": APP_NAME, "uid": str(user.id)},
        ).first()
        is not None
    )


def studio_image_made(db: Session, user: User) -> bool:
    """An image was generated in a Studio chat (``image_generations.session_id``)."""
    return db.query(
        db.query(ImageGeneration.id)
        .filter(ImageGeneration.user_id == user.id, ImageGeneration.session_id.isnot(None))
        .exists()
    ).scalar()


def studio_video_made(db: Session, user: User) -> bool:
    """Editing or upscaling an existing clip does not complete the video creation example."""
    return db.query(
        db.query(VideoGeneration.id)
        .filter(
            VideoGeneration.user_id == user.id,
            VideoGeneration.status.notin_(("failed", "canceled")),
            VideoGeneration.model.notin_((*CHANGER_BY_MODEL, *UPSCALER_BY_MODEL)),
        )
        .exists()
    ).scalar()


def character_made(db: Session, user: User) -> bool:
    """The user has a character element: the start band's "Create your character" goes."""
    return db.query(
        db.query(Element.id).filter(Element.user_id == user.id, Element.category == "character").exists()
    ).scalar()


def setup_read(db: Session, user: User) -> HomeSetupRead:
    connections = (
        db.query(SocialConnection)
        .filter(SocialConnection.user_id == user.id, SocialConnection.platform.in_(SETUP_PLATFORMS))
        .order_by(SocialConnection.created_at, SocialConnection.id)
        .all()
    )
    # A channel paused past the plan's channels is not one of the user's channels here.
    paused = paused_connection_ids(db, user.id)
    if paused:
        connections = [c for c in connections if c.id not in paused]
    readable = [c for c in connections if c.platform in VOICE_PLATFORMS]
    voice_ready = any(has_voice(db, c) for c in connections)
    ai_connected = connect_ai_via(db, user)[0] is not None
    # A key with no successful call yet needs a test, not another key.
    key_pending = not ai_connected and db.query(db.query(McpOAuthGrant.id).filter(
        McpOAuthGrant.user_id == user.id,
        McpOAuthGrant.kind == "api_key",
        McpOAuthGrant.token_version == (user.token_version or 0),
        McpOAuthGrant.revoked_at.is_(None),
        McpOAuthGrant.paused_at.is_(None),
    ).exists()).scalar()
    return HomeSetupRead(
        account_connected=bool(connections),
        # Oldest first (the query's order): each network where it was first connected.
        connected_platforms=list(dict.fromkeys(c.platform for c in connections)),
        voice_ready=voice_ready,
        voice_connection_id=None if voice_ready or not readable else readable[0].id,
        ai_connected=ai_connected,
        setup_client=setup_client(user),
        key_pending=key_pending,
        first_post=first_post_done(db, user),
        signup_method=signup_method(user),
        studio_scheduled=studio_scheduled(db, user),
        studio_link_used=studio_link_used(db, user),
        studio_image_made=studio_image_made(db, user),
        studio_video_made=studio_video_made(db, user),
        character_made=character_made(db, user),
    )
