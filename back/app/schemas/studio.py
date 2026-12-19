"""Request and response schemas for the unified AI Studio workspace."""

import uuid
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

MAX_PROJECT_TITLE_CHARS = 120

# What a post project was started from, fixed for the chat's life. The graph routes on it:
# "agent" (the Studio input, every new chat from the start page) and "assist" (the old Post
# assistant card) get the consultant with web / KB / post history and the writer hand-off;
# idea / link / draft (the old cards, feeds, MCP, Customize) are pure generation. Absent on
# pre-Studio sessions (treated as assist).
StudioSource = Literal["idea", "link", "draft", "assist", "agent"]
# Which product a chat belongs to. "posts" = the AI Post Studio (/studio). "assistant"
# = a legacy Account Assistant chat (that product left Postory): no longer
# creatable or listed, only still readable. Written into ADK session state at creation
# and never changed after; absent on pre-split rows, which are all "posts".
StudioSurface = Literal["posts", "assistant"]
# A row of the chat list. The Formatter's "formatter" rows went with its page.
StudioProjectType = Literal["ai"]


class RenameStudioProjectRequest(BaseModel):
    title: str = Field(min_length=1, max_length=MAX_PROJECT_TITLE_CHARS)

    @field_validator("title")
    @classmethod
    def normalize_title(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Title must not be empty")
        return value


class StudioProjectRenameResponse(BaseModel):
    id: uuid.UUID
    type: StudioProjectType
    title: str


class StudioProjectAccount(BaseModel):
    """One account a chat writes for, as its row in the chat list shows it."""

    id: uuid.UUID
    platform: Optional[str] = None
    username: Optional[str] = None
    display_name: Optional[str] = None
    avatar_url: Optional[str] = None


class StudioProjectSummary(BaseModel):
    id: uuid.UUID
    type: StudioProjectType
    title: str
    preview: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    # The chat's accounts, the main one first.
    accounts: list[StudioProjectAccount] = []
    activity_state: Literal["idle", "processing"] = "idle"
    # It has a live public link: anyone with it reads the chat.
    is_public: bool = False


class PaginatedStudioProjectsResponse(BaseModel):
    projects: list[StudioProjectSummary]
    next_cursor: Optional[str] = None
    has_more: bool = False
