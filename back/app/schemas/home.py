"""The start page's attention strip — ``GET /api/home/attention``.

Deliberately narrow: every field is read by a row of the strip on ``/app``.
"""

from datetime import datetime
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel

AttentionKey = Literal[
    "failed_posts",
    "failed_replies",
    "overdue_reminders",
    "reconnect",
    "suspended_accounts",
    "stale_style",
    # Comments under the user's own posts from the last 7 days still without an
    # answer: the row opens a Home chat that drafts the replies.
    "unanswered_comments",
]


class HomeAttentionAccount(BaseModel):
    """One connected account as the "needs attention" strip reads it: who it is
    and whether it needs reconnecting, is paused by the plan, or failed its
    import."""

    connection_id: UUID
    platform: str
    handle: Optional[str] = None
    # Drives the avatar initials fallback, as on the accounts page.
    display_name: Optional[str] = None
    avatar_url: Optional[str] = None
    needs_reconnect: bool = False
    # Why, when `needs_reconnect`: `reauth` (legacy X sign-in must be upgraded),
    # else the dead token status — `expired` | `revoked` | `refresh_failed`.
    reconnect_reason: Optional[str] = None
    suspended: bool = False
    # processing | completed | error — what the on-connect import is doing.
    processing_status: Optional[str] = None
    # Instagram only: `instagram_login` | `facebook_login`, the way the row was
    # connected, so Reconnect opens the same tile; else null.
    auth_variant: Optional[str] = None


class HomeAttention(BaseModel):
    """An actionable finding plus how many records it affects."""

    key: AttentionKey
    count: int = 1


class HomeFailedReplies(BaseModel):
    """Answers to one account's received replies that failed to send.

    Counted with the received-replies page's own ``answer=failed`` filter, so
    the number is exactly what that filtered page lists.
    """

    connection_id: UUID
    handle: Optional[str] = None
    platform: str = "x"
    count: int = 0


class HomeStaleStyle(BaseModel):
    """An account whose style profile the writer follows was last built 30+ days
    ago (``home_dashboard/style.py``); its row opens the AI-profile tab."""

    connection_id: UUID
    handle: Optional[str] = None
    platform: str = "x"
    refreshed_at: datetime


class HomeUnansweredComments(BaseModel):
    """One channel's comments to answer (``home_dashboard/attention.unanswered_comments_section``):
    received in the last 7 days, under the user's own posts, with no answer yet —
    read from what is stored, never refreshed."""

    connection_id: UUID
    handle: Optional[str] = None
    platform: str = "x"
    count: int = 0


class HomeAttentionRead(BaseModel):
    """``GET /api/home/attention`` — the start page's "needs attention" strip."""

    # The connection the attention was scoped to; NULL = all accounts.
    scope_connection_id: Optional[UUID] = None
    attention: list[HomeAttention] = []
    # Every connection, whatever the scope: rows name the in-scope ones.
    accounts: list[HomeAttentionAccount] = []
    # Per archive account in scope; feeds the `failed_replies` rows.
    failed_replies: list[HomeFailedReplies] = []
    # Per account in scope; feeds the `stale_style` rows.
    stale_styles: list[HomeStaleStyle] = []
    # Per channel in scope whose comments Postory reads (`RECEIVED_PLATFORMS`);
    # feeds the `unanswered_comments` row.
    unanswered_comments: list[HomeUnansweredComments] = []


SetupClient = Literal["chatgpt", "claude", "codex", "n8n", "make", "zapier", "api"]


class HomeSetupRead(BaseModel):
    """``GET /api/home/setup`` — the facts the start page's band picks its blocks by.

    Each read from real rows (``services/home_dashboard/setup.py``).
    """

    # An X, Threads or Bluesky account is connected.
    account_connected: bool = False
    # The networks connected (within ``SETUP_PLATFORMS``), each once, in the order
    # first connected: one network alone gets "Add another network".
    connected_platforms: list[str] = []
    # One of those accounts has a voice to write in (the chat agent's own gate).
    voice_ready: bool = False
    # Where "Teach it your voice" opens while no voice is ready: the first
    # connected account. NULL once a voice is ready or with no account.
    voice_connection_id: Optional[UUID] = None
    # A live AI-app grant, or a key that made a successful call (the journey's ``connect_ai``).
    ai_connected: bool = False
    # A post queued or published (the journey's ``first_post``).
    first_post: bool = False
    # How the account was made: "email" (a password), "google" or "x" (that sign-in alone).
    signup_method: Literal["email", "google", "x"] = "email"
    # A suggested starting point, never evidence of a successful connection.
    setup_client: Optional[SetupClient] = None
    key_pending: bool = False
    # A post the Studio made or scheduled has a schedule.
    studio_scheduled: bool = False
    # A Studio chat read a link.
    studio_link_used: bool = False
    # An image was made in a Studio chat.
    studio_image_made: bool = False
    # A video was asked for, anywhere.
    studio_video_made: bool = False
    # The user has a character element.
    character_made: bool = False
