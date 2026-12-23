"""What ``GET /api/public/chat/{token}`` answers.

Anyone with the URL reads it, so every field is declared here and filled one by one
(``services/shared_chat_view.py``); no private schema is ever nested or serialized. No id of
a user, a chat, a post, an account or a file; no price, balance, instruction, tool call,
thought or error.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel

from app.schemas.public_post import PublicPostLook

MediaKind = Literal["image", "video", "audio"]


class SharedChatAccount(BaseModel):
    """A social account as its posts show it to the world."""

    platform: Optional[str] = None
    handle: Optional[str] = None
    display_name: Optional[str] = None
    avatar_url: Optional[str] = None
    verified_type: Optional[str] = None
    #: What stands before the handle: "@", or "" where it is a name.
    handle_prefix: str = "@"


class SharedChatPostMedia(BaseModel):
    url: str
    media_type: str
    mime_type: str
    width: Optional[int] = None
    height: Optional[int] = None
    duration_seconds: Optional[float] = None


class SharedChatPostPart(BaseModel):
    kind: Literal["thread", "finisher", "comment"]
    text: str
    media: list[SharedChatPostMedia]


class SharedChatPostVersion(SharedChatAccount, PublicPostLook):
    """One account's version of a post."""

    parts: list[SharedChatPostPart]


class SharedChatPost(BaseModel):
    #: "Post 2": its place on the chat's board, what the replies call it.
    number: int
    accounts: list[SharedChatPostVersion]


class SharedChatMedia(BaseModel):
    """A photo, video or audio of a message: sent by the user, or made in the chat."""

    kind: MediaKind
    #: None: past its 30 days, the file is gone.
    url: Optional[str] = None
    poster_url: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    seconds: Optional[float] = None
    name: Optional[str] = None
    #: "Photo 3": its number in the chat, what the messages call it.
    number: Optional[int] = None
    #: One made in the chat: the words it was made from, and the post it is on now.
    made: bool = False
    prompt: Optional[str] = None
    on_post: Optional[int] = None


class SharedChatFile(BaseModel):
    """A file a reply shows inline by ``ref``, an opaque name of this answer alone."""

    ref: str
    url: str
    kind: Literal["image", "video", "audio", "link"]
    host: str = ""
    name: Optional[str] = None


class SharedChatDocument(BaseModel):
    """A document the user sent: its name, never its text."""

    name: str
    pages: Optional[int] = None


class SharedChatPage(BaseModel):
    """A page or selection the user shared from Chrome: its site, never its address (it may carry a token)."""

    title: str = ""
    host: str = ""
    text: str = ""


class SharedChatSource(BaseModel):
    title: str = ""
    url: str


class SharedChatDelivery(BaseModel):
    """One account an action published to, with its live post."""

    account: SharedChatAccount
    status: Literal["publishing", "published", "failed"]
    url: Optional[str] = None


class SharedChatAction(BaseModel):
    """What a reply did with a post: "Scheduled", "Published"."""

    action: Literal[
        "draft_saved", "scheduled", "queued", "moved", "cancelled", "archived", "restored", "opened", "published",
    ]
    #: Where it stands now, when that is no longer what the reply did.
    current: Optional[Literal["cancelled", "moved", "scheduled", "publishing", "published", "failed"]] = None
    at: Optional[datetime] = None
    on_post: Optional[int] = None
    accounts: list[SharedChatAccount] = []
    deliveries: list[SharedChatDelivery] = []


class SharedChatMessage(BaseModel):
    role: Literal["user", "agent"]
    content: str = ""
    sent_at: datetime
    media: list[SharedChatMedia] = []
    files: list[SharedChatFile] = []
    documents: list[SharedChatDocument] = []
    page: Optional[SharedChatPage] = None
    sources: list[SharedChatSource] = []
    actions: list[SharedChatAction] = []


class SharedChatResponse(BaseModel):
    #: Empty: the chat has no name yet.
    title: str = ""
    messages: list[SharedChatMessage]
    posts: list[SharedChatPost]


class ChatShareLinkResponse(BaseModel):
    url: str
    created_at: datetime


class ChatShareLinkStateResponse(BaseModel):
    """The chat's live public link, or ``link: null`` when it is private."""

    link: Optional[ChatShareLinkResponse] = None
