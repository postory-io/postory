"""Whether an LLM provider's keys can serve a call, kept across restarts and deploys.

One row per provider. A provider with several keys (a direct route, `direct_routes`)
keeps each key's spent fact in ``spent_keys``, ``{key_id: {"since": iso, "reason": str}}``,
with no expiry: a key there is skipped by every process until a re-check finds it
answering. ``empty_since``/``reason`` say since when and why the provider can serve no
call (NULL while it can), for readers of the row alone. On the openrouter row they are
its key-limit state (`openrouter_limit`).
"""

from datetime import datetime

from sqlalchemy import DateTime, String, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class LlmProviderState(Base):
    __tablename__ = "llm_provider_states"

    #: The provider id (``openrouter``, or a direct route's).
    provider: Mapped[str] = mapped_column(String(32), primary_key=True)
    #: When the keys went empty (a keyed provider: a copy of the last spent fact once every key is spent); NULL while not.
    empty_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: The refusal behind ``empty_since``.
    reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    #: A keyed provider: each spent key's fact, ``{key_id: {"since": iso, "reason": str}}``.
    spent_keys: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    last_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: What the last re-check found.
    last_check_result: Mapped[str | None] = mapped_column(String(200), nullable=True)
    #: Who ran it: "cli", or what ``--by`` named.
    last_check_by: Mapped[str | None] = mapped_column(String(200), nullable=True)
    #: When the provider is next checked (OpenRouter's limit reset, `openrouter_limit`).
    next_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
