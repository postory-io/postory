import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSON, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

# Account statuses that block every authenticated surface, admin included.
# Owned here beside the ``status`` column it constrains, so callers outside the
# web layer (``app.mcp``, ``app.services.publish``) do not have to import a
# FastAPI dependency module for it. ``app.api.deps`` re-exports it.
BLOCKED_STATUSES = ("banned", "suspended")


class User(Base):
    """User model for authentication."""

    __tablename__ = "users"

    # Media auto-delete periods in days (``services/media_retention.py``); zero means never.
    # Files that came with a post or chat: on drafts only, counted from the last edit of the drafts,
    # never from before ``media_draft_retention_from`` (the period's start: the migration for accounts
    # that existed then, signup after), so no draft lost a file the day the period began.
    media_draft_retention_days: Mapped[int] = mapped_column(Integer, nullable=False, default=90, server_default="90")
    media_draft_retention_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(),
    )
    # Files that came with a post or chat, nothing holding them: counted from their last use. The
    # column keeps its first name, "media_retention_days" (no rename the running code reads).
    media_published_retention_days: Mapped[int] = mapped_column(
        "media_retention_days", Integer, nullable=False, default=30, server_default="30",
    )
    # Library files (``keep_in_library``) no draft or schedule holds: counted from their last use.
    media_library_retention_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # Where a new file that arrives on its own (a post, chat, AI image or API file) lands in the
    # library; None: General (``media_library.copy_into_library``). A deleted folder clears it.
    media_default_folder_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("media_folders.id", ondelete="SET NULL", name="fk_users_media_default_folder", use_alter=True),
        nullable=True,
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    email: Mapped[str] = mapped_column(
        String(255),
        unique=True,
        nullable=False,
        index=True,
    )
    name: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
    )
    avatar_url: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )
    # The interface language the user chose (front ``lib/i18n/config.ts`` LOCALES); NULL: their browser's.
    locale: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)
    password_hash: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
    )
    google_id: Mapped[Optional[str]] = mapped_column(
        String(255),
        unique=True,
        nullable=True,
        index=True,
    )
    # X (Twitter) numeric user id, set when the account was created through — or
    # later linked to — "Continue with X". This is the identity anchor for X
    # sign-in: the handle can be renamed at any time, the id cannot. Unique via a
    # partial index (most rows are NULL).
    x_user_id: Mapped[Optional[str]] = mapped_column(
        String(64),
        nullable=True,
    )
    # Handle at link time, kept only so the account can be recognised
    # without a live X call. Never used for lookups — it is not stable.
    x_username: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
    )
    is_email_verified: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
    )
    # The account works though nobody proved its address: this installation sends no letters, or it is its owner's
    # (services/owner.py). Only its password or its own X sign-in opens it: no letter goes to the address, and
    # nothing that merely holds the same address (Google, X, a password reset) is let in.
    admitted_unconfirmed: Mapped[bool] = mapped_column(
        default=False,
        server_default="false",
        nullable=False,
    )
    is_admin: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
    )
    # Explicitly marks Postory-owned QA/E2E accounts. These accounts may reuse a
    # provider identity without taking ownership away from a real customer.
    is_test_user: Mapped[bool] = mapped_column(
        default=False,
        server_default="false",
        nullable=False,
    )
    # Sees and uses the networks still in Meta-style app review (a provider's
    # ``release = "preview"``), as an admin does (``networks.registry.network_available``).
    is_app_reviewer: Mapped[bool] = mapped_column(
        default=False,
        server_default="false",
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(20),
        default="active",
        nullable=False,
    )
    status_reason: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )
    # Monotonic counter that makes an issued JWT revocable. It travels in the
    # token as the ``ver`` claim and is re-checked against this row on every
    # authenticated request, so bumping it invalidates *every* token previously
    # issued for this user. Bumped on password change, password reset, a
    # ban/suspend, and "log out everywhere" — see services/session_revocation.py.
    #
    # A token minted before this column existed carries no ``ver`` claim and is
    # read as 0, so the rollout does not sign anyone out.
    token_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default="0",
        default=0,
    )
    email_verification_token: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
    )
    # This token had no lifetime at all, while its password-reset
    # twin below has enforced one hour since day one. A verification link sitting
    # in a years-old inbox still auto-logged the account in and minted a fresh
    # 30-day session.
    #
    # NULL means "no expiry recorded" and is honoured, not rejected — same
    # semantics as ``password_reset_expires``. That is what lets the rollout skip
    # a backfill: every link already in flight when the column was added keeps
    # working, and so do the tokens written by paths that do not set it
    # (the admin panel).
    email_verification_expires: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # When the mailbox was first proven (verification click, Google, or X's
    # confirmed email) — the durable cohort anchor for activation, since the
    # Product analytics `user_registered` event is best-effort. Written only through
    # ``mark_email_verified``; first verification wins, never overwritten.
    # NULL on rows verified before this column existed (no backfill) and on
    # rows verified directly.
    email_verified_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # Funnel the signup came from (the sign-up link's ?ref, e.g. a free tool),
    # on every path: email, X and Google (Google since ANALYTICS 2026-12; before it,
    # NULL on every Google row). Captured at registration but only reported to product analytics once the address is verified —
    # see ``registration_event_pending`` below.
    signup_source: Mapped[Optional[str]] = mapped_column(
        String(64),
        nullable=True,
    )
    # First-touch landing data (path, referrer, utm, click id) and the latest
    # Product analytics session id the browser sent at signup or an account checkout
    # (``services/first_touch.py``). Read by ``user_registered``
    # and ``first_cash_payment``. Not PII.
    attribution: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    # True between "row created by /auth/register" and "user_registered sent to
    # Product analytics". An email signup is only a real signup once the mailbox is
    # proven: anyone can type a typo'd or someone else's address, and counting
    # those inflated the registration funnel. ``verify_email`` fires the event
    # and clears this flag, so it also keeps the event one-per-user.
    #
    # Google signups never set it — Google has already verified the address, so
    # they report at creation time.
    registration_event_pending: Mapped[bool] = mapped_column(
        nullable=False,
        server_default="false",
        default=False,
    )
    password_reset_token: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
    )
    password_reset_expires: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    agent_preferences: Mapped[Optional[dict]] = mapped_column(
        JSON,
        nullable=True,
        default=None,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
    last_login_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    onboarding_checklist: Mapped[Optional[dict]] = mapped_column(
        JSON,
        nullable=True,
        default=None,
    )
    # The DB column keeps its historical name. `users` is loaded on nearly every
    # authenticated request, and a compat VIEW cannot shadow a column on a table
    # that keeps its own name — renaming it would turn the migrate→swap window
    # into an app-wide UndefinedColumn storm rather than a feature-level one.
    # Same reasoning as the shield_* columns.
    calendar_preferences: Mapped[Optional[dict]] = mapped_column(
        "planner_preferences",
        JSON,
        nullable=True,
        default=None,
    )
    onboarding_completed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # When the default skills were first copied to this user.
    skills_seeded_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # The defaults' version (``skill_defaults.defaults_version``) this user's default rows follow; another one
    # brings them to the code's text on the next read (``skills.ensure_seeded``).
    skill_defaults_version: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    # Retired: no code reads it; kept so historical values survive.
    profile_audit_monthly_limit: Mapped[Optional[int]] = mapped_column(
        Integer,
        nullable=True,
    )
    # Current plan slug (see app/plans.py).
    plan: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default="free",
        default="free",
    )
    # Anchor for the monthly usage period (re-set when the plan changes); NULL = created_at.
    plan_started_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # End of the plan's credit window begun at ``plan_started_at``; NULL = no plan ever.
    credit_period_end: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # May buy credit packs, channels and room with no plan.
    payg_access: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        server_default="false",
    )
    # How the current plan was assigned: system | manual | stripe | trial | gift.
    plan_source: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default="system",
        default="system",
    )
    # Expiry of a manual or gifted plan; NULL = no expiry.
    plan_expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # When the account's trial was used; NULL = still trial-eligible.
    trial_used_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # While in the future, the account is in AccessState.GRACE; NULL = none.
    grace_deadline: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # ----------------------------------------------------------------------- #
    # Billing: a mirror of the payment provider's state, written by its webhook sync.
    # ----------------------------------------------------------------------- #
    # The provider's customer id, stored before checkout so an early webhook maps back.
    stripe_customer_id: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
    )
    # Active or most recent subscription id.
    stripe_subscription_id: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
        index=True,
    )
    # Raw subscription status from the provider; NULL when never subscribed.
    subscription_status: Mapped[Optional[str]] = mapped_column(
        String(30),
        nullable=True,
    )
    # The plan the subscription is for, whatever ``plan`` is right now.
    subscription_plan: Mapped[Optional[str]] = mapped_column(
        String(20),
        nullable=True,
    )
    # First paid invoice of the current subscription; NULL in its trial.
    subscription_paid_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # Why the last trial asked for was not given; cleared by the next checkout.
    trial_refusal: Mapped[Optional[str]] = mapped_column(
        String(20),
        nullable=True,
    )
    # When a gifted plan was switched on.
    gift_plan_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # End of the current paid period.
    current_period_end: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # True when the user asked to cancel at the period's end.
    cancel_at_period_end: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        server_default="false",
    )
    # A percent off the subscription's charges until the date (a coupon at the payment provider).
    discount_percent: Mapped[Optional[int]] = mapped_column(nullable=True)
    discount_ends_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # A pending plan change at period end; both NULL = none.
    scheduled_plan: Mapped[Optional[str]] = mapped_column(
        String(20),
        nullable=True,
    )
    scheduled_change_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # True while billing is paused because the account is blocked.
    subscription_paused: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        server_default="false",
    )
    # When the subscription entered past_due; NULL = not past due.
    past_due_since: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # Payment retry stage of the current past-due episode.
    dunning_stage: Mapped[int] = mapped_column(
        default=0,
        nullable=False,
        server_default="0",
    )
    # Last on-demand sync from the provider, to throttle repeated refreshes.
    subscription_synced_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # The open, unpaid checkout session for a plan; cleared when it completes or expires.
    subscription_checkout_session_id: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
    )
    # That session's expiry.
    subscription_checkout_expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # "Pause AI access": one switch that stops every connected MCP client from
    # using the account at all — reads included — without revoking anything, so
    # the user can turn it back on and keep their connections. Checked on every
    # tool call (mcp/registry), in mcp/gates.require_writer and at MCP delivery
    # time (services/publish/mcp_authorization). NULL = not paused. The
    # timestamp (rather than a boolean) tells support WHEN the brake was pulled.
    # The DB column keeps its original name `mcp_writes_paused_at`: renaming it
    # would break every container still on the old code between a deploy's
    # migrate step and its container swap. Only the attribute says "access".
    mcp_access_paused_at: Mapped[Optional[datetime]] = mapped_column(
        "mcp_writes_paused_at",
        DateTime(timezone=True),
        nullable=True,
    )
    # "Manually approve publishing in Postory". Off (the default): the user's ask
    # is the yes, and preflight_publish stores the proposal already approved
    # (``approved_via: "chat"``). On: every publish-now and reply batch of a
    # signed-in AI app waits for approval on the Postory approval page, and a
    # chat-approved token minted before the switch is refused when spent
    # (mcp/publish_ops.verify_token). Scheduling never waits.
    mcp_require_browser_approval: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )
    # The account an AI app acts on when the user names none: one
    # per user, so every grant and client shares it (``mcp/default_account``).
    # Set and cleared only by the user's own words through
    # ``set_default_account``. NULL = no default. Disconnecting the account
    # deletes its row, and the FK clears this.
    mcp_default_connection_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "social_connections.id",
            ondelete="SET NULL",
            name="fk_users_mcp_default_connection_id",
            use_alter=True,
        ),
        nullable=True,
    )

    __table_args__ = (
        # One mailbox, one account: unique on lower(email).
        Index("ix_users_email_lower_unique", func.lower(email), unique=True),
        Index("ix_users_google_id", "google_id", unique=True, postgresql_where=google_id.isnot(None)),
        # Partial index for the hourly grace/trial sweep: only the legacy cohort
        # mid-migration has a deadline at all, so indexing the NULLs would be
        # nearly the whole table for nothing.
        Index(
            "ix_users_grace_deadline",
            "grace_deadline",
            postgresql_where=grace_deadline.isnot(None),
        ),
        # Partial unique index: one Postory account per X account, but nearly
        # every row has no X identity at all (multiple NULLs must be allowed).
        Index(
            "ix_users_x_user_id",
            "x_user_id",
            unique=True,
            postgresql_where=x_user_id.isnot(None),
        ),
        # Partial unique index: a payment customer maps to exactly one user, but
        # many users have no customer yet (multiple NULLs must be allowed).
        Index(
            "ix_users_stripe_customer_id",
            "stripe_customer_id",
            unique=True,
            postgresql_where=stripe_customer_id.isnot(None),
        ),
        # The dunning sweep scans only rows with an open episode, which is
        # almost none of them — a partial index keeps that half-hourly query off
        # the full users table without paying for an index over every other row.
        Index(
            "ix_users_past_due_since",
            "past_due_since",
            postgresql_where=past_due_since.isnot(None),
        ),
    )

    @property
    def is_admitted(self) -> bool:
        """Whether the account may be used, which a confirmed address is the usual reason for."""
        return self.is_email_verified or bool(self.admitted_unconfirmed)

    def mark_email_verified(self, now: Optional[datetime] = None) -> None:
        """Mark the mailbox proven; stamp ``email_verified_at`` only the first time.

        Every product verification path calls this, so the flag and the stamp
        land in the caller's same commit and can never diverge between paths.
        """
        self.is_email_verified = True
        if self.email_verified_at is None:
            self.email_verified_at = now or datetime.now(timezone.utc)
