"""A user's Sets: saved starting points for a new post.

A Set holds the accounts a post goes to (ordered, first = primary), each
account's own post settings, optional starter parts, a first comment and its
wait, labels and Auto-plug — never media, a time, a repeat or a reply target.
``content`` is the versioned snapshot ``schemas.post_set.PostSetContent``
validates; ``name`` is unique per user, case-insensitively.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

#: The longest Set name (the column's length).
MAX_SET_NAME_CHARS = 40
#: How many accounts a Set holds: the draft cap MCP, the API and the chat hold
#: (``mcp.draft_inputs.MAX_DRAFT_ACCOUNTS``; a test keeps the two equal).
MAX_SET_ACCOUNTS = 10
#: How many Sets one user may keep (every plan).
MAX_SETS_PER_USER = 50


class PostSet(Base):
    __tablename__ = "post_sets"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(MAX_SET_NAME_CHARS), nullable=False)
    content: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    __table_args__ = (
        Index("uq_post_sets_user_lower_name", "user_id", text("lower(name)"), unique=True),
    )
