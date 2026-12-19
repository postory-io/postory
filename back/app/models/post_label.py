"""A user's own labels on their posts (the UI says "tags").

Not ``tags`` / ``Tag``: that name is the blog's (``models/tag.py``). A label is
the user's (``name`` unique per user, case-insensitively) with a colour that is
a palette TOKEN name, never a hex: the front draws ``var(--<token>)`` from its
own palette (``front/src/app/globals.css``), so a label keeps to the one
palette in light and dark. ``LABEL_COLORS`` is the one list; the front reads it
from ``back/contracts/post_label_colors.json`` (``scripts/contracts``).

``post_label_links`` ties a label to a post; both sides cascade, so deleting a
label or a post drops its links and nothing else.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, validates

from app.database import Base

#: The palette tokens a label may take (CSS custom properties of globals.css,
#: without the ``--``): the neutral, the two accents, the three state colours
#: and the four surface tints. A new token is a line here plus the contract
#: regen; the column is free text so no migration is needed.
LABEL_COLORS: tuple[str, ...] = (
    "idle",
    "ink",
    "spot",
    "spot-2",
    "run",
    "wait",
    "block",
    "surface-lavender",
    "surface-mint",
    "surface-sage",
    "surface-blush",
)
#: A label made without a colour (the MCP draft tools name labels only).
DEFAULT_LABEL_COLOR = "idle"
#: The longest label name (the column's length).
MAX_LABEL_NAME_CHARS = 40
#: How many labels one user may have, and one post may carry.
MAX_LABELS_PER_USER = 50
MAX_LABELS_PER_POST = 10


class PostLabel(Base):
    __tablename__ = "post_labels"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(MAX_LABEL_NAME_CHARS), nullable=False)
    color: Mapped[str] = mapped_column(String(16), nullable=False, default=DEFAULT_LABEL_COLOR)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("uq_post_labels_user_lower_name", "user_id", text("lower(name)"), unique=True),
    )

    @validates("color")
    def _palette_color(self, _key, value: str) -> str:
        """Every ORM write keeps to the palette, not only the service's (which
        answers ``label_color_invalid`` first): a raw colour like ``blue`` is
        no token the front can draw."""
        if value not in LABEL_COLORS:
            raise ValueError(f"Label colour must be a palette token, not {value!r}")
        return value


class PostLabelLink(Base):
    __tablename__ = "post_label_links"

    post_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("posts.id", ondelete="CASCADE"), primary_key=True
    )
    label_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("post_labels.id", ondelete="CASCADE"), primary_key=True
    )

    __table_args__ = (Index("ix_post_label_links_label_id", "label_id"),)
