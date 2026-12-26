"""What one tool call of a chat brought into its turn (``GET /api/sessions/{id}/tool-sources/{call_id}``,
``services/sessions/tool_sources.py``)."""

from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.schemas.session import ConnectorVoice


class ToolSourceLink(BaseModel):
    """One source a web search cited."""

    url: str
    title: Optional[str] = None


class ToolSourceResponse(BaseModel):
    """The outside content one tool call put before the model, as the model read it."""

    kind: Literal["web_search", "link", "connector"]
    tool: str = Field(description="The call's tool name.")
    title: Optional[str] = Field(default=None, description="A search's query; a connector call's connection name.")
    url: Optional[str] = Field(default=None, description="The link a page was read from.")
    text: str = Field(default="", description="What the call returned, cut to its first 20 KB.")
    markdown: bool = Field(default=False, description="The text is markdown (a page, a search summary).")
    truncated: bool = Field(default=False, description="The text is a cut: only its first `shown_bytes` are here.")
    shown_bytes: int = 0
    sources: list[ToolSourceLink] = Field(default_factory=list, description="The sources a search cited.")
    args: Optional[str] = Field(default=None, description="A connector call's arguments as JSON, secrets masked.")
    status: Optional[Literal["ok", "error", "needs_approval", "running", "done", "denied", "expired",
                             "unavailable"]] = Field(
        default=None, description="A connector call's state: a write waits on the user's approval, runs, ran or "
                                  "was denied or expired; `unavailable` once nothing tells of it any more (its "
                                  "connection is gone and so is its record).")


class ToolWidgetResponse(BaseModel):
    """The connector's own card of one call's answer (MCP Apps), for a frame with scripts alone allowed."""

    html: str = Field(description="The card's whole document, its content policy in it.")
    data: dict = Field(description="What it draws: the answer's `_meta`, posted to it as a tool result.")


class MediaRefItem(BaseModel):
    """One media ref of a chat reply, resolved (``GET /api/sessions/{id}/media-refs``,
    ``services/sessions/media_refs.py``)."""

    ref: str = Field(description="The ref as the reply wrote it: a connector's `<8 hex>:<n>` or a library file id.")
    url: str = Field(description="The file's link, verbatim from the user's own connector result or library.")
    kind: Literal["image", "video", "audio", "link"]
    name: Optional[str] = Field(default=None, description="The file's name, when known.")
    host: str = Field(description="The link's host.")


class MediaRefsResponse(BaseModel):
    """The refs found; an unknown, another user's or another chat's ref is absent."""

    items: list[MediaRefItem] = Field(default_factory=list)


class MediaRefSaveRequest(BaseModel):
    """A connector file a reply shows, to put in the user's Media (``POST /api/sessions/{id}/media-refs/save``)."""

    ref: str = Field(max_length=16, description="The reply's connector ref, `<8 hex>:<n>`.")


class MediaRefSaved(BaseModel):
    """The Media file a connector ref was saved as — the same bytes already there are that file."""

    asset_id: str
    name: str
    media_type: str
    url: Optional[str] = None
    duration_seconds: Optional[float] = None
    duplicate: bool = Field(default=False, description="The same file was in Media already: nothing new was stored.")
    audio_n: Optional[int] = Field(default=None, description="An audio's number in this chat (\"Audio N\"); none when a "
                                                              "reply is being written.")
    voice: Optional[ConnectorVoice] = Field(default=None, description="The named voice it was spoken in (a "
                                                                     "text_to_speech's voice_id), when one was.")
