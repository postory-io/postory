"""An account's publish prefs — today its finisher (``connection_publish_prefs``)."""

import uuid
from typing import Any, Optional

from pydantic import BaseModel, Field, field_validator

from app.schemas.post import MAX_FIRST_COMMENT_CHARS, normalize_delay_seconds

#: The most parts a thread can have (``post_variants.MAX_VARIANT_PARTS``).
MAX_FINISHER_MIN_PARTS = 25


class PublishPrefsResponse(BaseModel):
    """The finisher: a closing part sent after every thread of at least
    ``finisher_min_parts`` parts on this account (``services/post_plan.py``).
    ``supported`` is False on a network that sends no reply chain."""

    connection_id: uuid.UUID
    supported: bool
    finisher_enabled: bool = False
    finisher_text: Optional[str] = None
    finisher_delay_seconds: Optional[int] = None
    finisher_min_parts: int = 2
    #: What the owner chose here the last time they published, for the settings that start at it
    #: (``x-postory-remembered``, ``services/publish/remembered``); {} before the first time.
    last_settings: dict[str, Any] = Field(default_factory=dict)


class PublishPrefsUpdate(BaseModel):
    """Supplied fields only. The text is checked against the account's own
    limit; an enabled finisher needs text."""

    finisher_enabled: Optional[bool] = None
    finisher_text: Optional[str] = Field(default=None, max_length=MAX_FIRST_COMMENT_CHARS)
    # Wait after the last thread part; null/0 = straight after it (1 min .. 2 h).
    finisher_delay_seconds: Optional[int] = None
    finisher_min_parts: Optional[int] = Field(default=None, ge=1, le=MAX_FINISHER_MIN_PARTS)

    @field_validator("finisher_delay_seconds", mode="before")
    @classmethod
    def validate_delay(cls, v: Optional[int]) -> Optional[int]:
        return normalize_delay_seconds(v)
