"""Media library request/response schemas."""

import uuid
from datetime import datetime
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.schemas.element import Category, ElementRef
from app.schemas.skill import SkillCoverRef


class MediaPostAccount(BaseModel):
    """An account a post goes out on (its own or a schedule's)."""

    id: uuid.UUID
    platform: str
    username: Optional[str] = None
    display_name: Optional[str] = None
    avatar_url: Optional[str] = None


class MediaAssetPost(BaseModel):
    """One post a library file is on (the tile's "in N posts")."""

    id: uuid.UUID
    # As the posts list shows it; "other" for a status no tab has (a failed post).
    status: Literal["draft", "scheduled", "published", "other"]
    # Published: when it went out; scheduled: its next slot; a draft: its last edit.
    date: Optional[datetime] = None
    # The post's first words.
    excerpt: str = ""
    accounts: list[MediaPostAccount] = []


MediaSource = Literal["upload", "post", "chat", "ai", "api", "connector"]


class MediaAssetAi(BaseModel):
    """The AI model that made a file (its generation): the tile's "AI-generated · <model>"."""

    model_id: str
    # The model's display name; a model no longer offered: its id.
    model_name: str


class MediaAssetAiInput(BaseModel):
    """One input of the generation that made a file (``services/media_ai_inputs``): an image's input
    photo (``photo``, or ``example`` for a style example), a video's ``start`` / ``end`` photo, a
    ``reference`` clip, a ``reference_photo`` (a logo, a product it shows) or a ``reference_audio`` (the sound it
    follows) — the ref the generate endpoints take back (``kind``, ``id``)."""

    role: Literal["photo", "example", "start", "end", "reference", "reference_photo", "reference_audio"]
    kind: Literal["chat_photo", "chat_video", "post_media", "library"]
    id: uuid.UUID
    media_type: Literal["image", "video", "audio"]
    #: While it is the caller's live file; None once deleted or expired (``available`` False).
    url: Optional[str] = None
    #: A video's or an audio's length.
    seconds: Optional[float] = None
    #: Its library file, when it has one (a library input itself, a post's or a chat's copy of one).
    asset_id: Optional[uuid.UUID] = None
    #: An audio's file name (a reference audio's tile names it).
    name: Optional[str] = None
    available: bool = False


class MediaAssetAiDetail(MediaAssetAi):
    """The preview's AI facts: the model, the user's own request and when it was asked, and — for an
    Edit that starts again from them — the prompt the model got, the settings and the inputs."""

    prompt: str
    created_at: datetime
    kind: Literal["image", "video"] = "image"
    generation_id: Optional[uuid.UUID] = None
    #: The model a new generation from it uses: a retired model's stand-in; None when none is offered.
    current_model_id: Optional[str] = None
    #: The prompt the model got, when Postory wrote one from the words.
    sent_prompt: Optional[str] = None
    aspect: Optional[str] = None
    resolution: Optional[str] = None
    #: A video's length and sound.
    duration_s: Optional[int] = None
    sound: Optional[bool] = None
    inputs: list[MediaAssetAiInput] = []


class MediaFolderRef(BaseModel):
    id: uuid.UUID
    name: str


class MediaAssetResponse(BaseModel):
    id: uuid.UUID
    url: str
    media_type: str
    mime_type: str
    file_size: int
    file_name: str
    folder_id: Optional[uuid.UUID] = None
    width: Optional[int] = None
    height: Optional[int] = None
    duration_seconds: Optional[float] = None
    alt_text: Optional[str] = None
    created_at: datetime
    last_used_at: Optional[datetime] = None
    # How many of the user's posts hold a copy of this file.
    used_in_posts: int = 0
    # Up to 10 of those posts, most recently changed first (the library list; the preview: all).
    posts: list[MediaAssetPost] = []
    # How the file arrived: a Media-page upload, a post file, a chat photo, an AI image, MCP / API.
    source: MediaSource = "upload"
    # True when the file sent was already in the library (same bytes): this
    # is that file, and no room was taken (a confirm's id then differs).
    duplicate: bool = False
    # True: the user put it in the library (the library period); false: it
    # came with a post or chat (the drafts and published periods).
    keep_in_library: bool = True
    # When the cleanup will delete it (``media_retention``); None while a
    # schedule, repeat, send, element or skill holds it, or its period is "never".
    auto_delete_at: Optional[datetime] = None
    # The AI model that made it (an AI image); None for any other file.
    ai: Optional[MediaAssetAi] = None


class MediaAssetElement(ElementRef):
    """An element holding the file, linked from its preview."""

    category: Category


class MediaAssetDetail(MediaAssetResponse):
    """One file in full for its preview: every post it is on (``posts``, not capped),
    its folder (None: General) and, for an AI image, the model and the prompt."""

    folder: Optional[MediaFolderRef] = None
    ai: Optional[MediaAssetAiDetail] = None
    # Every element holding it, in the user's order.
    elements: list[MediaAssetElement] = []


DraftRetentionDays = Literal[0, 7, 30, 90]
PublishedRetentionDays = Literal[0, 7, 30, 90]
LibraryRetentionDays = Literal[0, 30, 90, 180, 365]


class MediaRetention(BaseModel):
    """The media auto-delete periods in days (0 = never): post files on
    drafts after the drafts' last edit, post files nothing holds after their
    last use, library files no draft or schedule holds after their last use."""

    drafts: DraftRetentionDays
    published: PublishedRetentionDays
    library: LibraryRetentionDays


class MediaRetentionUpdate(BaseModel):
    """Only the periods sent change."""

    drafts: Optional[DraftRetentionDays] = None
    published: Optional[PublishedRetentionDays] = None
    library: Optional[LibraryRetentionDays] = None


class AffectedPost(BaseModel):
    id: str
    title: str


class AffectedChat(BaseModel):
    id: str
    # "" while the chat has no title: the reader names it in the user's language.
    title: str


class MediaLibrarySettings(BaseModel):
    """Media settings past the auto-delete periods."""

    # Where a new file from a post, chat, AI or the API lands; None: General.
    default_folder_id: Optional[uuid.UUID] = None


class MediaLibrarySettingsUpdate(BaseModel):
    """Only the fields sent change; ``default_folder_id`` null sets General."""

    default_folder_id: Optional[uuid.UUID] = None


class MediaImpact(BaseModel):
    bytes: int
    files: int
    posts: list[AffectedPost]
    chats: list[AffectedChat]
    elements: list[ElementRef] = []
    # The skills that lose their cover.
    skills: list[SkillCoverRef] = []


class MediaLibraryUsage(BaseModel):
    """Confirmed files plus pending direct-upload reservations."""

    files: int
    bytes: int
    # The room in bytes; None when the user is not limited (enforcement off).
    max_bytes: Optional[int] = None
    # More held than the room allows (the room shrank): nothing new fits.
    over_limit: bool = False


class MediaLibraryPage(BaseModel):
    items: list[MediaAssetResponse]
    total: int
    usage: MediaLibraryUsage


class MediaFolderResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    parent_id: Optional[uuid.UUID]
    name: str


class MediaFolderCounts(BaseModel):
    """The files each folder shows when opened: its own, not its subfolders'."""

    # General: the unfiled files.
    root: int
    # Folder id -> its files; a folder with none is absent.
    folders: dict[uuid.UUID, int]


FolderName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00]+$")]


class CreateMediaFolderRequest(BaseModel):
    name: FolderName
    parent_id: Optional[uuid.UUID] = None


class RenameMediaFolderRequest(BaseModel):
    name: FolderName


class MoveMediaAssetsRequest(BaseModel):
    asset_ids: list[uuid.UUID] = Field(min_length=1, max_length=10_000)
    folder_id: Optional[uuid.UUID]


class ReorderMediaAssetsRequest(MoveMediaAssetsRequest):
    anchor_id: uuid.UUID
    placement: Literal["before", "after"]


class LibraryVideoFrameRequest(BaseModel):
    """The moment of a library video to take as a still (Save frame), in seconds from its start."""

    at_seconds: float = Field(..., ge=0, le=36000)


class SaveToLibraryRequest(BaseModel):
    """Put one of the user's attachments in the library."""

    media_id: uuid.UUID


Md5Hex = Annotated[str, StringConstraints(to_lower=True, pattern=r"^[0-9a-fA-F]{32}$")]


class MultipartUploadParts(BaseModel):
    part_size: int
    received: list[int]
    upload_urls: dict[int, str]


class LibraryUploadRequest(BaseModel):
    resumable: bool = False
    keep_in_library: bool = True
    file_name: str = Field(min_length=1, max_length=255)
    mime_type: str = Field(min_length=1, max_length=100)
    file_size: int = Field(gt=0, le=2**63 - 1)
    folder_id: Optional[uuid.UUID] = None
    # MD5 of the bytes about to be PUT: a file already in the library answers
    # ``duplicate`` and nothing is sent.
    content_md5: Optional[Md5Hex] = None
    # The file the user picked, when the browser changed it first (a downsized
    # image): its MD5 and size, matched the same way.
    original_md5: Optional[Md5Hex] = None
    original_size: Optional[int] = Field(default=None, gt=0, le=2**63 - 1)
    # Where the file comes from when it is not kept (``keep_in_library`` false): a
    # composer file ("post", the default) or a chat video ("chat"). A kept file is "upload".
    source: Optional[Literal["post", "chat"]] = None


class LibraryUploadResponse(BaseModel):
    multipart: bool = False
    # The pending file to PUT and confirm; the existing file when ``duplicate``.
    asset_id: uuid.UUID
    # None when ``duplicate``: nothing to send.
    upload_url: Optional[str] = None
    duplicate: bool = False
    # The file already holding those bytes, when ``duplicate``.
    asset: Optional[MediaAssetResponse] = None


class LibraryAssetUpdateRequest(BaseModel):
    """Change a library file: only the fields sent change."""

    # Its new name; the extension stays, sent or not.
    file_name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    # Set or clear (null or "") the file's own alt.
    alt_text: Optional[str] = Field(default=None, max_length=1000)
    # True moves it into the library (the library period); false back among
    # the post files (the drafts and published periods).
    keep_in_library: Optional[bool] = None


class BulkDeleteRequest(BaseModel):
    # BULK_DELETE_MAX (services/media_library.py).
    asset_ids: list[uuid.UUID] = Field(min_length=1, max_length=100)
    # Confirm removal of files from the posts, elements and skills that use them.
    force: bool = False


class AssetInUse(BaseModel):
    id: uuid.UUID
    post_ids: list[uuid.UUID]
    # The elements holding it.
    elements: list[ElementRef] = []
    # The skills it is the cover of.
    skills: list[SkillCoverRef] = []


class BulkDeleteResponse(BaseModel):
    # Gone from the library.
    deleted: list[uuid.UUID]
    # Kept: posts, elements or skills hold them and ``force`` was not set.
    in_use: list[AssetInUse]
    # Kept: storage refused the delete; try again.
    failed: list[uuid.UUID]
    # No live file of the caller has this id (another user's, unknown or
    # already deleted): nothing was touched.
    not_found: list[uuid.UUID]


class AttachFromLibraryRequest(BaseModel):
    asset_id: uuid.UUID
    # 1-based thread part (part 1 when omitted).
    part: int = Field(default=1, ge=1, le=100)
    # The composer's part instead, as a web upload names it: a
    # saved part by its segment id, or ``unplaced`` for one only the composer has.
    segment_id: Optional[uuid.UUID] = None
    unplaced: bool = False
    # None: the file's own alt; "" clears it on this attachment.
    alt_text: Optional[str] = Field(default=None, max_length=1000)
