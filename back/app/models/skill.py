import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Skill(Base):
    """A saved instruction (as in Claude Code). On and
    ``auto_apply`` ("Use automatically"), it is offered to the model by its name and ``description`` ("when to
    use") and applies where the model reads that a request fits, or ``always`` attaches it by code to every piece
    of work of its kind; ``auto_apply`` off: only its /slug applies it (Claude Code's
    disable-model-invocation). ``enabled`` off: applied nowhere, still listed in Settings.

    kind: ``general`` (a post's text; chosen, images and videos too), ``image`` (images only) or ``video`` (AI
    videos only). The defaults (``services.skill_defaults``) are rows marked ``is_default``: never deleted, only
    turned off; while ``customized`` is false their text follows the code (``services.skills.ensure_seeded``).
    ``auto_apply`` is the user's own switch: the defaults' sync never touches it.
    """

    __tablename__ = "skills"
    __table_args__ = (UniqueConstraint("user_id", "slug", name="uq_skills_user_slug"),)

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    # When to use it: what the model reads to choose it ("" = the start of its instructions stands in).
    description: Mapped[str] = mapped_column(String(300), nullable=False)
    instructions: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(
        String(16), nullable=False, default="general", server_default="general"
    )
    # Use automatically: the model may choose it by its description (or code attaches an ``always`` one); off,
    # only its /slug applies it. The user's, never synced from a default's code.
    auto_apply: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    # Attached by code to every piece of work of its kind (a post's text, an image, a video), never chosen.
    always: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    # A default the user edited (name, "when to use", instructions, kind or always): it keeps their text and no
    # longer follows the code's.
    customized: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    is_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    # Its own cover: an image of the user's media library. A deleted file's id may
    # stay: the skill then shows the cover it has without one. A live one is kept from automatic
    # cleanup (``skill_covers``).
    cover_asset_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("media_assets.id", ondelete="SET NULL"), nullable=True, index=True,
    )
    order: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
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
