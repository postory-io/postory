"""API routes package."""

from app.api.routes.home import router as home_router
from app.api.routes.assistant import router as assistant_router
from app.api.routes.auth import router as auth_router
from app.api.routes.auth_x import router as auth_x_router
from app.api.routes.profile import router as profile_router
from app.api.routes.connectors import router as connectors_router
from app.api.routes.creator_settings import router as creator_settings_router
from app.api.routes.posts import router as posts_router
from app.api.routes.posts_session import router as posts_session_router
from app.api.routes.publish_tasks import router as publish_tasks_router
from app.api.routes.link_preview import router as link_preview_router
from app.api.routes.notification_preferences import router as notification_preferences_router
from app.api.routes.notifications import router as notifications_router
from app.api.routes.calendar_history import router as calendar_history_router
from app.api.routes.references import router as references_router
from app.api.routes.sessions import router as sessions_router
from app.api.routes.studio import router as studio_router
from app.api.routes.mcp_oauth import router as mcp_oauth_router
from app.api.routes.media import router as media_router
from app.api.routes.scheduled_posts import router as scheduled_posts_router
from app.api.routes.telegram import router as telegram_router
from app.api.routes.x_data import router as x_data_router

__all__ = [
    "assistant_router",
    "home_router",
    "auth_router",
    "auth_x_router",
    "profile_router",
    "connectors_router",
    "creator_settings_router",
    "posts_router",
    "posts_session_router",
    "publish_tasks_router",
    "link_preview_router",
    "references_router",
    "mcp_oauth_router",
    "media_router",
    "scheduled_posts_router",
    "notification_preferences_router",
    "notifications_router",
    "calendar_history_router",
    "sessions_router",
    "studio_router",
    "telegram_router",
    "x_data_router",
]
