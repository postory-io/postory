import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

#: An element's categories (product decision 3); ``other`` when it has no file.
CATEGORIES = ("character", "prop", "location", "brand", "voice", "other")
OTHER = "other"
#: A voice: one audio sample of how someone speaks (an ElevenLabs voice-over, an
#: upload), the reference audio a video model that takes it speaks in; its text says the voice in words.
VOICE = "voice"
#: The categories that take photos only: every image model and the video models we run take who or
#: what is in a picture from photos; a reference video (Seedance) carries motion and camera, not a face or a product.
PHOTO_ONLY = ("character", "prop", "location")
#: A voice keeps one sample: MP3 or WAV (``videos.references.AUDIO_MIMES``) of 2–15 s (Seedance's reference audio
#: contract); no other category keeps audio.
VOICE_SAMPLE_MIN_SECONDS, VOICE_SAMPLE_MAX_SECONDS = 2, 15


class Element(Base):
    """One element (was a Brand kit item): a name, a
    ``@slug``, a category, a text and up to four library files (images or videos, the first its
    cover; a voice's one audio sample) a user calls into a chat message, an image or a video by ``@slug``."""

    __tablename__ = "elements"
    __table_args__ = (
        UniqueConstraint("user_id", "slug", name="uq_elements_user_slug"),
        CheckConstraint(f"category IN ({', '.join(repr(c) for c in CATEGORIES)})", name="ck_elements_category"),
    )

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
    #: One of :data:`CATEGORIES`: how the element is used (``other``: anything — its words go in as they are, its
    #: files as plain references).
    category: Mapped[str] = mapped_column(String(16), nullable=False, default=OTHER, server_default=OTHER)
    text: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    # MediaAsset ids (strings) in the user's order. A deleted file's id stays, shown as
    # unavailable; a live one is kept from automatic cleanup (``element_files``).
    asset_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    #: A character's own voice: a voice element of the user's; a video naming the character speaks in
    #: it with no voice named (``videos.element_refs.named``). Only a character has one; null when it has none or the
    #: voice was deleted.
    voice_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("elements.id", ondelete="SET NULL"), nullable=True,
    )
    #: A character's places, ids of the user's location elements in order: for the user to find a
    #: hero's places, and for the chat to offer them — none is ever used by default. Only a character has them; a
    #: location deleted leaves them (``elements.delete_element``).
    location_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    #: A character's props (its clothes, glasses, things), ids of the user's prop elements in order:
    #: as its places are — none goes into an image or a video by itself.
    prop_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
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
