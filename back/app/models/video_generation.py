"""AI video generations.

One row per "Generate" a user pressed for a video (the dialog, the chat's offer
card, MCP or the REST API): the model and settings asked for, the price shown,
the provider's job, and what came of it. ``services/videos`` writes it; the
worker tasks ``app.tasks.videos.submit_video`` / ``poll_video`` run it.

* ``status``: ``queued`` → ``running`` (submitted: ``provider_job_id``,
  ``submitted_at``) → ``finalizing`` (a worker claimed the finished video to store
  it: ``finalize_claimed_at``) → ``succeeded`` | ``failed``. ``error_code`` is set
  on ``failed`` only (CHECK); none of the failures charges.
* ``price_credits`` is the price shown — the cap of the charge, and the hold an
  open row keeps out of every spender's balance (``plan_limits.generation_holds``);
  ``credits_charged`` what the ledger row took (0 when none was written).
* ``idempotency_key`` is the client's per-press key: a retried request with the
  same key answers the same row. ``offer_id``: the chat offer card this press came
  from (the card's own key), so the session read finds its generation.
* ``start_ref`` / ``end_ref``: the first / last frame's photo, one reference as
  ``image_generations.references`` holds them (``{"kind": …, "id": "<uuid>"}``,
  ``images.references``); NULL: none.
* ``skills``: the user's skills the clip was made with (the request's own and its words'
  ``/slug``s, then the chat router's picks at the submit); ``reference_videos``: the clips
  a model that takes one follows, priced at the request. NULL: none.
* ``reference_photos``: the photos a model that takes one puts into the scene (a logo, a product, a
  character), ``[{kind, id}]`` as ``start_ref``; NULL: none.
* ``reference_audios``: the sound a model that takes one follows (a beat, a voice, a song),
  ``[{kind, id, seconds}]`` as ``reference_videos`` (a library or a post's audio); NULL: none.
* Where the video goes (``target``): the media library (``folder_id``, no FK: a
  folder deleted meanwhile is the root), a post (``post_id``, ``segment_id`` a
  thread part other than the first, ``target_unplaced`` a part only the composer
  has, as ``image_generations``; ``replace_media_id`` the post's video a
  regenerate replaces) or a chat (``session_id`` the ADK session).
* Finalisation reservation: ``stored_media_id`` / ``stored_asset_id`` /
  ``stored_attachment_id`` are generated and committed before any storage helper
  runs; the helpers create with that id or return the row already there, so a
  replayed or concurrent poll never makes a second media row, attachment or
  library copy. ``media_id`` / ``asset_id`` / ``chat_attachment_id`` are the
  results, set when stored.

The charge itself lives on ``ai_credit_transactions`` (kind ``video``,
``video_generation_id`` under a partial unique index), so it outlives this row.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

VIDEO_GENERATION_STATUSES = ("queued", "running", "finalizing", "succeeded", "failed")
#: The open ones: they hold their price out of the balance until they end.
VIDEO_OPEN_STATUSES = ("queued", "running", "finalizing")
VIDEO_TARGETS = ("library", "post", "chat")


class VideoGeneration(Base):
    __tablename__ = "video_generations"
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key", name="uq_video_generations_user_key"),
        CheckConstraint(
            "status IN ('queued', 'running', 'finalizing', 'succeeded', 'failed')",
            name="ck_video_generations_status",
        ),
        CheckConstraint(
            "(status = 'failed') = (error_code IS NOT NULL)",
            name="ck_video_generations_error_code",
        ),
        CheckConstraint(
            "target IN ('library', 'post', 'chat')",
            name="ck_video_generations_target",
        ),
        CheckConstraint(
            "target <> 'chat' OR session_id IS NOT NULL",
            name="ck_video_generations_chat_session",
        ),
        CheckConstraint(
            "replace_media_id IS NULL OR target = 'post'",
            name="ck_video_generations_replace_post",
        ),
        Index("ix_video_generations_user_created", "user_id", "created_at"),
        # The open ones: the credit hold of every spender and the stale sweep.
        Index(
            "ix_video_generations_open",
            "user_id",
            postgresql_where=text("status IN ('queued', 'running', 'finalizing')"),
        ),
        # The chat session read resolves an offer card to its generation.
        Index(
            "ix_video_generations_offer",
            "user_id",
            "offer_id",
            postgresql_where=text("offer_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    error_code: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    #: ``services/videos/models`` key (the OpenRouter model id).
    model: Mapped[str] = mapped_column(String(80), nullable=False)
    #: Unused: video templates are gone — nothing reads or writes it. Kept one release so the
    #: swap's old containers still select it; a contract migration drops it (expand → contract).
    template_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    #: The user's words ("" when a start frame stands alone).
    prompt: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default=text("''"))
    #: The motion prompt the model got (the prompt writer's, or the words as they are).
    sent_prompt: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    aspect: Mapped[str] = mapped_column(String(8), nullable=False)
    duration_s: Mapped[int] = mapped_column(Integer, nullable=False)
    resolution: Mapped[str] = mapped_column(String(8), nullable=False)
    sound: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    start_ref: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    end_ref: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    #: ``[{id, slug, name, kind, auto}]``: the skills it was made with (``videos.skills``).
    skills: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    #: ``[{kind, id, seconds}]``: the clips a model that takes one follows (``videos.references``).
    reference_videos: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    #: ``[{kind, id}]``: the photos a model that takes one puts into the scene (``videos.models.takes_reference_photos``).
    reference_photos: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    #: ``[{kind, id, seconds}]``: the audio a model that takes one follows (``videos.models.takes_reference_audio``).
    reference_audios: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    #: ``{kind, id, seconds}``: the clip this one continues (``videos.models.continues_by``).
    continue_ref: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)

    target: Mapped[str] = mapped_column(String(16), nullable=False)
    # The post the video is for; SET NULL so a deleted post keeps the record.
    post_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("posts.id", ondelete="SET NULL"), nullable=True
    )
    # A thread part other than the first; NULL = part 1.
    segment_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("post_segments.id", ondelete="SET NULL"), nullable=True
    )
    # The part asked for, kept when the part is removed (``segment_id`` turns NULL then),
    # as ``image_generations.target_segment_id``.
    target_segment_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    # A part only the composer has (as ``image_generations.target_unplaced``).
    target_unplaced: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    #: A post's video: True once it is on its post (a regenerate's swap done too), False
    #: when it went into the library instead (``place_reason``); NULL until decided.
    placed: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    #: Why a post's video went into the library: ``post_unavailable`` (deleted, published,
    #: mid-publish, or its upload refused) | ``part_gone`` | ``media_rules`` (the part's
    #: networks no longer take it) | ``replace_gone`` (the video it replaces was removed) |
    #: ``replace_failed``.
    place_reason: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    #: A chat destination: the ADK session id (``chat_attachments.session_id``).
    session_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    #: A library destination's folder (no FK: one deleted meanwhile is the root).
    folder_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    #: The post's video a regenerate replaces (no FK: it is gone once replaced).
    replace_media_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)

    price_credits: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    credits_charged: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), nullable=False, default=Decimal("0"), server_default=text("0")
    )
    #: OpenRouter's reported cost of the job (plus the prompt writer's, when known).
    provider_cost_usd: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 6), nullable=True)
    #: The provider's job; of a long upscale only its count of parts (``parts-3``): the jobs are in ``part_job_ids``.
    provider_job_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    #: A long upscale's jobs, one per part, comma-separated in order (``videos.upscale_parts``).
    part_job_ids: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    submitted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    #: A worker's claim to store the finished video; taken over only once it is old.
    finalize_claimed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # The finalisation reservation (no FKs: the rows may not exist yet).
    stored_media_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    stored_asset_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    stored_attachment_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    # The results.
    media_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("post_media.id", ondelete="SET NULL"), nullable=True
    )
    asset_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("media_assets.id", ondelete="SET NULL"), nullable=True
    )
    chat_attachment_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("chat_attachments.id", ondelete="SET NULL"), nullable=True
    )

    idempotency_key: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    #: The surface that asked (dialog, chat, mcp, api), for analytics.
    source: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    offer_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
