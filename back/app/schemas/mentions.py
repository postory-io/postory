"""Mention search answers (``api/routes/mentions.py``)."""

from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel


class MentionCandidateResponse(BaseModel):
    """One account a post may mention: insert ``@`` + ``handle`` (a Bluesky
    handle is the full ``name.bsky.social``). ``verified`` null = not known."""

    handle: str
    display_name: Optional[str] = None
    avatar_url: Optional[str] = None
    verified: Optional[bool] = None
    source: Literal["archive", "lookup", "search"]


class MentionSearchResponse(BaseModel):
    """``state`` is the account's ``mention_search`` capability; anything but
    ``available`` answers no results (Threads has no public search)."""

    connection_id: UUID
    platform: str
    state: Literal["available", "needs_reconnect", "not_available_yet", "unsupported"]
    query: str
    results: list[MentionCandidateResponse]
