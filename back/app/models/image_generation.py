"""AI image generations.

One row per "Generate" a user pressed in the AI image dialog (composer or
Studio): the prompt, the model and aspect asked for, the price the dialog
showed, and what came of it. ``services/images`` writes it; the worker task
``app.tasks.images.generate_image`` runs it.

* ``status``: ``queued`` → ``running`` → ``succeeded`` | ``failed``.
* ``error_code`` (``failed`` only): ``refused_by_provider`` · ``timeout`` ·
  ``no_image`` · ``provider_error`` · ``provider_unavailable`` (our account at the provider
  cannot pay) · ``post_unavailable`` ·
  ``storage_unavailable`` · ``reference_unavailable`` · ``library_full`` ·
  ``internal_error`` · ``subscription_logged_out`` · ``subscription_limited`` ·
  ``subscription_unavailable`` (a local run's Codex subscription could not draw).
  None of them charges.
* ``price_credits`` is the price the dialog showed — the cap of the charge;
  ``credits_charged`` what the ledger row took (0 when none was written).
* ``idempotency_key`` is the client's per-press key: a retried request with the
  same key answers the same row and starts nothing new.
* ``references``: the input photos, in order — ``[{"kind": "chat_photo" |
  "post_media", "id": "<uuid>"}]`` (at most 3; ``[]`` = text only).
  ``aspect`` is the resolved ratio when "match photo" was asked.
* Where the image goes: a post (``post_id``, as before; ``replace_media_id`` is
  the post's media it takes the place of), a chat (``post_id`` NULL,
  ``session_id`` the ADK session, ``chat_attachment_id`` the chat photo made) or
  the media library (``to_library``, ``folder_id`` the folder asked).
  ``asset_id``: the gallery file this generation made, on every path (a post's and a
  chat's image is a gallery file too; a twin already there is linked) — the gallery's
  AI mark, model and prompt (``media_library_list.ai_of``).
  ``replaced_photo_key``: the chat photo the replaced media was, if any. A post's image is
  also a photo of the chat whose board holds that post: ``chat_attachment_id`` with no
  ``session_id`` (``images.post_chat``).
* ``sent_prompt``: the text the image model got beyond Postory's fixed template — the
  prompt with the guidance sent after it (a chat turn's skills and the post's words),
  or the prompt the writer made from it (a post's image);
  NULL when nothing was added (the prompt alone was sent).
* ``sheet``: ``character`` | ``location`` — drawn by the Create character or Create location
  skill from an AI app or the API: the Element category it is offered to be saved as on every
  read (``mcp.image_ops.with_offer``). NULL on any other image.

The charge itself lives on ``ai_credit_transactions`` (kind ``image``,
``image_generation_id`` under a partial unique index), so it outlives this row.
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

IMAGE_GENERATION_STATUSES = ("queued", "running", "succeeded", "failed")
IMAGE_GENERATION_ERRORS = (
    "refused_by_provider",
    "timeout",
    "no_image",
    "provider_error",
    "provider_unavailable",
    "post_unavailable",
    "storage_unavailable",
    "reference_unavailable",
    "library_full",
    "internal_error",
    "subscription_logged_out",
    "subscription_limited",
    "subscription_unavailable",
)


class ImageGeneration(Base):
    __tablename__ = "image_generations"
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key", name="uq_image_generations_user_key"),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')",
            name="ck_image_generations_status",
        ),
        CheckConstraint(
            "(status = 'failed') = (error_code IS NOT NULL)",
            name="ck_image_generations_error_code",
        ),
        Index("ix_image_generations_user_created", "user_id", "created_at"),
        # The open ones: the credit hold at request time and the stale sweep.
        Index(
            "ix_image_generations_open",
            "user_id",
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
        Index(
            "ix_image_generations_generation_id", "generation_id",
            postgresql_where=text("generation_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # The post the image is for; SET NULL so a deleted post keeps the record.
    post_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("posts.id", ondelete="SET NULL"), nullable=True
    )
    # A thread part other than the first; NULL = part 1.
    segment_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("post_segments.id", ondelete="SET NULL"), nullable=True
    )
    # The part asked for, with no foreign key: ``segment_id`` turns NULL (part 1) when
    # that part is removed, this stays — the worker then stores nothing.
    target_segment_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    # The image is for a part only the composer has: its row is
    # stored ``unplaced``, never on part 1.
    target_unplaced: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    sent_prompt: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    #: ``services/images/models.IMAGE_MODELS`` key.
    model: Mapped[str] = mapped_column(String(80), nullable=False)
    aspect: Mapped[str] = mapped_column(String(8), nullable=False)
    #: The resolution tier asked and priced (``models.Resolution.id``); NULL on older
    #: rows: their model's default tier.
    resolution: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    error_code: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    price_credits: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    credits_charged: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), nullable=False, default=Decimal("0"), server_default=text("0")
    )
    #: OpenRouter's ``usage.cost`` for the call, when it sent one — plus the prompt writer's
    #: call when one wrote the prompt and its cost is known: what was charged on.
    provider_cost_usd: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 6), nullable=True)
    media_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("post_media.id", ondelete="SET NULL"), nullable=True
    )
    idempotency_key: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    #: The input photos (see the module docstring).
    references: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    #: The post media this image replaces (no FK: it is gone once replaced).
    replace_media_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    #: When the replaced media was a copy of a chat photo: that photo's key
    #: (``chat_attachments.attach.photo_key``), written by ``images.store.on_post``.
    replaced_photo_key: Mapped[Optional[str]] = mapped_column(String(12), nullable=True)
    #: A chat destination: the ADK session id (``chat_attachments.session_id``).
    session_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    chat_attachment_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("chat_attachments.id", ondelete="SET NULL"), nullable=True
    )
    #: A library destination: no post and no chat; ``folder_id`` the folder
    #: asked (no FK: one deleted meanwhile is the root). ``asset_id``: the gallery file
    #: this generation made, on every path (see the module docstring).
    to_library: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    folder_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    asset_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("media_assets.id", ondelete="SET NULL"), nullable=True
    )
    #: The post generation whose run asked for this image (``post_generations``),
    #: set at its reservation: a late finish counts to it. NULL on any other image.
    generation_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("post_generations.id", ondelete="SET NULL"), nullable=True
    )
    #: A sheet's Element category (see the module docstring).
    sheet: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
