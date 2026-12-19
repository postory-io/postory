import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSON, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.utils.encrypted_type import EncryptedText


class SocialConnection(Base):
    """Social media platform connection for a user."""

    __tablename__ = "social_connections"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id"),
        nullable=False,
        index=True,
    )
    platform: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )
    platform_user_id: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
    )
    # Exempt connections (``social_account_ownership_exempt``) do not participate in the global
    # provider-account ownership constraint. Persisting the decision lets
    # PostgreSQL enforce the normal-user invariant with a partial unique index.
    ownership_exempt: Mapped[bool] = mapped_column(
        Boolean,
        server_default="false",
        default=False,
        nullable=False,
    )
    platform_username: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
    )
    # LinkedIn vanity id (migration). The OIDC connect reads
    # no vanity name, so nothing writes this today — it stays DECLARED (not
    # dropped) so autogenerate doesn't propose destroying the column.
    linkedin_public_id: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
    )
    platform_display_name: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
    )
    platform_avatar_url: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )
    verified_type: Mapped[Optional[str]] = mapped_column(
        String(20),
        nullable=True,
    )
    # X only: the account's X subscription as X reports it to the account's own
    # token (Basic / Premium / PremiumPlus, "None" when free); NULL until read.
    # Premium Basic posts past 280 with no checkmark, so verified_type cannot
    # tell it (services/post_length.publish_limit).
    subscription_type: Mapped[Optional[str]] = mapped_column(
        String(20),
        nullable=True,
    )
    # X and Threads: the space-separated OAuth scope string of the last token
    # grant, replaced on each one. X returns it (connect, sign-in, refresh);
    # Threads returns none, so a connect records the scopes it requested
    # (``connectors/threads_oauth.THREADS_SCOPES``). NULL = not known (granted
    # before this column, or another platform).
    granted_scopes: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )
    bio: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )
    last_posts: Mapped[Optional[dict]] = mapped_column(
        JSON,
        nullable=True,
    )
    last_replies: Mapped[Optional[dict]] = mapped_column(
        JSON,
        nullable=True,
    )
    last_reply_daily_counts: Mapped[Optional[list]] = mapped_column(
        JSON,
        nullable=True,
    )
    last_reply_daily_counts_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    access_token: Mapped[Optional[str]] = mapped_column(
        EncryptedText,
        nullable=True,
    )
    token_expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # Last successful OAuth grant/rotation. Background Bluesky maintenance uses
    # this independently of its one-hour access-token expiry.
    token_refreshed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    refresh_token: Mapped[Optional[str]] = mapped_column(
        EncryptedText,
        nullable=True,
    )
    token_status: Mapped[Optional[str]] = mapped_column(
        String(20),
        server_default="valid",
        nullable=True,
    )
    # OAuth protocol used for this connection: "oauth1" (legacy X, HMAC-SHA1) or
    # "oauth2" (X PKCE, Threads, LinkedIn). NULL for pre-migration rows. Drives the
    # forced-reconnect gate: X connections not on "oauth2" are blocked from all
    # API-usage actions until the user reconnects. See _is_oauth2 in x_connector.
    # Bluesky uses "atproto_oauth".
    auth_version: Mapped[Optional[str]] = mapped_column(
        String(20),
        nullable=True,
    )
    # Platform-specific OAuth session extras (JSON string, encrypted).
    # Bluesky: pds_url, authserver_iss, dpop_private_jwk, dpop nonces.
    platform_auth_meta: Mapped[Optional[str]] = mapped_column(
        EncryptedText,
        nullable=True,
    )
    processing_status: Mapped[Optional[str]] = mapped_column(
        String(20),
        nullable=True,
    )
    processing_error: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )
    # Stable code(s) for ``processing_error``, comma-joined when several
    # warnings are shown together — the front localises these and never prints
    # the English text. Written only through
    # ``app.services.connection_processing_issue``.
    processing_error_code: Mapped[Optional[str]] = mapped_column(
        String(200),
        nullable=True,
    )
    posts_fetched_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    replies_fetched_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # Threads reply-scope status, detected empirically (no Meta scope
    # introspection exists for a stored token). True = /me/replies succeeded
    # (has threads_read_replies) and/or reply-chain publish worked; False =
    # Meta returned code 10 "does not have permission" on reply read or publish;
    # NULL = unknown / not yet checked / non-Threads. A single flag intentionally
    # conflates threads_read_replies + threads_manage_replies: Meta requests both
    # together and one reconnect restores both, so last-writer-wins is fine here.
    reply_permission: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    processing_stage: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    new_posts_trained: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    # Audience metrics, persisted from the last fresh profile fetch (connect /
    # analyzer run / manual refresh) so the detail/insights pages can render
    # without re-billing the platform API on every page view. NULL until the
    # first refresh populates them; the detail builders coalesce NULL -> 0.
    followers_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    following_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    tweet_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # When we last fetched fresh profile metadata + counts for this connection.
    # Drives the periodic profile sweep's per-connection cadence (Threads/LinkedIn).
    profile_refreshed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # Set when the user paid for a new channel while this one sat paused:
    # it stays paused, unbilled and hidden until the user pays to wake it,
    # whatever room opens in the cap meanwhile (``plan_limits.connections``).
    paused_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    # Per-account settings fields
    enriched_bio: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    bio_override: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    bio_auto_enabled: Mapped[bool] = mapped_column(Boolean, server_default="true", nullable=False)

    writer_instructions: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    voice_matching_enabled: Mapped[bool] = mapped_column(Boolean, server_default="true", nullable=False)

    # When true, the publisher holds this connection's scheduled posts (they stay
    # pending). Nothing sets it since the plan-pause button went with calendar
    # tasks.
    is_plan_paused: Mapped[bool] = mapped_column(Boolean, server_default="false", nullable=False)

    # IANA tz name captured from user's browser (e.g. "America/Los_Angeles").
    # Used by the analyzer to label heatmaps and compute timing scores.
    tz: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    # Scheduled audit runs (per account), unused: nothing schedules them any more;
    # the columns stay for existing rows. `*_next_run_at` is the due cursor: NULL
    # while disabled, else the next tick.
    audit_auto_enabled: Mapped[bool] = mapped_column(
        Boolean, server_default="false", nullable=False
    )
    audit_auto_interval_days: Mapped[int] = mapped_column(
        Integer, server_default="3", nullable=False
    )
    audit_auto_next_run_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # The voice: a text style profile, no vectors. One model call
    # over the newest ~50 posts writes it with `enriched_bio` (connectors/analysis.py):
    # {tone, punctuation, casing, length, emoji, hashtags, phrases, examples[],
    # counters{...}, sample_size}. Built free at connect, then only by the
    # 1-credit "Refresh writing profile" (x_data/voice.py); nothing rebuilds it on a timer.
    voice_profile: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    # The user's own edit of the profile, as text; read instead of the auto one
    # while `voice_profile_auto` is false (`account_settings.get_resolved_voice`).
    # A rebuild writes `voice_profile` only, so an edit survives it.
    voice_profile_override: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    voice_profile_auto: Mapped[bool] = mapped_column(Boolean, server_default="true", nullable=False)
    # When `voice_profile` (with `enriched_bio`) was last built.
    voice_refreshed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # The language most of the account's own posts are written in (English name;
    # "" = read, no clear majority; NULL = never read). Studio writes a new post in
    # it when the user names no language; read with the voice and
    # re-read after 30 days by agents/graph/pipeline/account_language.py, its one writer.
    posting_language: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    posting_language_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # "user" when the user set `posting_language` on the Writing profile card: no read
    # ever overwrites it. NULL: read from the posts.
    posting_language_source: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)

    __table_args__ = (
        Index(
            "uq_social_connections_platform_account",
            "platform",
            "platform_user_id",
            unique=True,
            postgresql_where=text(
                "platform_user_id IS NOT NULL AND ownership_exempt IS FALSE"
            ),
        ),
        # Partial index for the hourly auto-run sweep: only enabled rows are
        # ever scanned, so the index stays tiny regardless of table size.
        Index(
            "ix_social_connections_audit_auto_due",
            "audit_auto_next_run_at",
            postgresql_where=text("audit_auto_enabled IS TRUE"),
        ),
    )
