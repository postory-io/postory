"""Auto-plug fields on the web app's post requests and responses.

Mixed into ``schemas/post.py``'s create, update and response models; the
narrow ``PUT /api/posts/{id}/auto-plug`` (``routes/post_auto_plug.py``) takes
``AutoPlugInput`` alone, as MCP's ``set_auto_plug`` and ``/api/v1`` do.
"""

import uuid
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

from app.services.plugs.config import MAX_LIKES, MIN_LIKES, WINDOW_MINUTES

#: Longer than any network's reply: the account's own limit is checked at save.
MAX_PLUG_REPLY_CHARS = 25000


class AutoPlugInput(BaseModel):
    """The plug as a save sends it: supplied fields only; a null
    ``plug_min_likes`` removes the plug."""

    # When the post gets this many likes within ``plug_window_minutes``…
    plug_min_likes: Optional[int] = Field(default=None, ge=MIN_LIKES, le=MAX_LIKES)
    plug_window_minutes: Optional[int] = None
    # …reply under part 1 with this text, and/or repost it.
    plug_reply: Optional[str] = Field(default=None, max_length=MAX_PLUG_REPLY_CHARS)
    plug_repost: Optional[bool] = None

    @field_validator("plug_window_minutes")
    @classmethod
    def validate_plug_window(cls, v: Optional[int]) -> Optional[int]:
        if v is not None and v not in WINDOW_MINUTES:
            raise ValueError(f"plug_window_minutes must be one of {', '.join(map(str, WINDOW_MINUTES))}")
        return v


class AutoPlugRunResponse(BaseModel):
    """One delivery's Auto-plug: watching its likes, or what it did."""

    id: uuid.UUID
    delivery_kind: Literal["scheduled", "direct"]
    delivery_id: uuid.UUID
    social_connection_id: uuid.UUID
    platform: str
    # watching | firing | fired | not_reached | failed | canceled
    status: str
    # Likes at the last check (null before the first).
    likes: Optional[int] = None
    min_likes: Optional[int] = None
    likes_at_fire: Optional[int] = None
    deadline_at: datetime
    # none | pending | sending | done | failed | unknown
    reply_status: str
    reply_url: Optional[str] = None
    repost_status: str
    # Why it failed or stopped (``services/plugs/codes.py``), and in words.
    error_code: Optional[str] = None
    reason: Optional[str] = None
    # The delivery's part 1 was deleted from the platform: nothing of it is left to show.
    deleted: bool = False


class AutoPlugFields(BaseModel):
    """The plug on a post response, and each delivery's run."""

    plug_min_likes: Optional[int] = None
    plug_window_minutes: Optional[int] = None
    plug_reply: Optional[str] = None
    plug_repost: bool = False
    auto_plug_runs: list[AutoPlugRunResponse] = []
