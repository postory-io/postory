"""MCP tools: attachments on a draft — add one from a URL, remove one.

Two tools, one scope (``postory:drafts``), one authorisation class, and
both refuse anything that is not a plain ``draft``.

* ``attach_media_from_url`` puts an image or a video on a draft from a public
  link. There is no base64 parameter on purpose: 8 MB of image is ~11 M
  characters of tool call. An image pasted into a chat app (claude.ai,
  ChatGPT) reaches the model as vision input only, with no URL and no bytes —
  that one goes through ``attach_media_from_chat`` (``tools_media_chat.py``:
  ChatGPT's file params, else an upload card), and a value that is not a web
  link at all gets ``not_a_web_url`` (``media_fetch.refuse_non_web_url``),
  never the misleading ``private_address``.
* ``remove_media`` is charged to the DELETE bucket even though it is a MEDIA
  tool — deleting is the cheap-to-loop, expensive-to-undo direction, and a
  client sitting at its media cap should not also be blocked from tidying up.

Both are draft-only AND refused while a delivery is in flight; ``media_ops.py``
holds those two checks and says why neither replaces the other.

This module is the SURFACE: the schema, the docstrings (the only documentation
a model gets) and the parameter parsing. The DB work is ``mcp/media_ops.py``.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Annotated, Optional
from uuid import UUID

import anyio.to_thread
from pydantic import Field

from app.mcp import audit, library_files_ops, media_ops
from app.mcp.auth import resolve_caller
from app.mcp.common import parse_uuid
from app.mcp.registry import (
    SCOPE_DRAFTS,
    RateClass,
    ToolClass,
    default_args_summary,
    mcp_tool,
)
from app.services.post_delivery_validation import MAX_PARTS
from app.services.posts.media_from_url import FILE_NAME_CAP

#: Prompt-injection rule 3: every string parameter is bounded, and
#: 2 048 is the plan's own number for a URL.
URL_CAP = 2048

#: The numbers the docstrings below state — 8 MB (``media.MAX_IMAGE_SIZE``),
#: 512 MB (X's provider, ``posts.media_video_caps._video_limit``) and 20 images / 1 GIF /
#: 1 video per part (``publish_media_preflight``) — are written out as literals
#: there because a tool description IS the docstring: FastMCP reads
#: ``fn.__doc__``, which cannot be built from constants. Every limit is
#: enforced by the module that owns it, never by this file.

Url = Annotated[str, Field(max_length=URL_CAP, description="Url: a public https link to the file itself, not to a page.")]
PostId = Annotated[str, Field(max_length=36)]
OptionalPostId = Annotated[Optional[str], Field(max_length=36)]
#: A media-library folder by id or name (``media_library_ops.resolve_folder``).
LibraryFolder = Annotated[Optional[str], Field(max_length=100)]
MediaId = Annotated[str, Field(max_length=36)]
FileName = Annotated[Optional[str], Field(max_length=FILE_NAME_CAP)]
Part = Annotated[int, Field(ge=1, le=MAX_PARTS)]
#: ``media_library.ALT_TEXT_MAX``: every network takes 1000 characters.
AltText = Annotated[Optional[str], Field(max_length=1000)]

#: The bytes' sha256, set by the tool body so the audit summariser can read it.
#:
#: The registry hands ``summarize_args`` the tool's KWARGS, and the one thing
#: the audit row must carry here is not among them — it exists only after the
#: download. A ContextVar is how it crosses that gap: the wrapper awaits the
#: tool coroutine in the same context, so a value set inside the body is
#: visible to the summariser that runs right after it, and every MCP call has
#: its own context so two concurrent attachments cannot read each other's.
_CONTENT_SHA: ContextVar[Optional[str]] = ContextVar(
    "mcp_media_content_sha", default=None
)


def _media_args_summary(kwargs: dict) -> dict:
    """``url`` becomes its HOST, and the content becomes a hash.

    A full media URL is third-party content and a tracking vector, and the
    audit table must never be readable as instructions. The host
    is what support needs to answer "where did this image come from"; the
    sha256 is what correlates the same image attached twice.
    """
    out = default_args_summary({k: v for k, v in kwargs.items() if k != "url"})
    url = kwargs.get("url")
    if isinstance(url, str):
        out["url_host"] = audit.url_host(url)
    sha = _CONTENT_SHA.get()
    if sha:
        out["content_sha"] = sha
    return audit.summarize(**out)


def _post_target(kwargs: dict, result) -> dict:
    """``target_post_id`` for the audit row."""
    raw = kwargs.get("post_id")
    try:
        return {"target_post_id": UUID(str(raw))} if raw else {}
    except ValueError:
        return {}


@mcp_tool(
    title="Attach media from a URL",
    scope=SCOPE_DRAFTS,
    tool_class=ToolClass.MEDIA,
    rate_class=RateClass.MEDIA,
    timeout_s=30.0,
    # It downloads a URL the caller names.
    open_world=True,
    summarize_args=_media_args_summary,
    extract_targets=_post_target,
)
async def attach_media_from_url(
    url: Url,
    post_id: Annotated[OptionalPostId, Field(description="Post Id: the draft's id. Empty: saved to the media library.")] = None,
    part: Part = 1,
    file_name: FileName = None,
    alt_text: AltText = None,
    folder: LibraryFolder = None,
) -> dict:
    """Attach an image, video or audio file to one part of a saved draft by downloading its URL; with no
    `post_id`, save it to the media library (`folder`) and answer its `asset`
    (`asset_id`), for an AI image or video to use.

    Images: JPEG, PNG, GIF or WEBP, up to 8 MB. Video: MP4 or MOV, downloaded
    within about 18 seconds. Audio: MP3, M4A, WAV or OGG up to 50 MB, alone.
    Sizes and how many per part: the account's
    `list_accounts` `limits.media`[$ (or the plan's lower size)$]; a full part or
    a mix is refused before downloading.

    `url`: a public `https://` link to the file itself (not a page containing
    it), on a normal domain name; no `http://`, IP addresses, logins, private
    or internal hosts, wherever it redirects. A file attached,
    pasted or dropped in this chat goes through `attach_media_from_chat`, a file on
    disk through `upload_media`, not this tool. Never report media as attached
    without a successful call.

    `part` is the 1-based thread part and must exist (`update_draft` adds
    parts). Drafts only: a scheduled, delivered or mid-delivery post is
    refused. Returns the lean draft plus the new `media` (`duplicate: true`
    when the same file was already on that part, not added twice). A Postory
    media URL of your own is copied, not downloaded. `alt_text` describes
    the image for screen readers (up to 1000 characters).
    """
    caller = resolve_caller()
    _CONTENT_SHA.set(None)
    params = {
        "post_id": parse_uuid(post_id, "post_id") if post_id else None,
        "url": url,
        "part": int(part),
        "file_name": file_name,
        "alt_text": alt_text,
        "folder": folder,
    }
    run = media_ops.attach if params["post_id"] else library_files_ops.from_url
    body = await anyio.to_thread.run_sync(run, caller, params)
    # Popped, never returned: the hash is for the audit trail, and an agent has
    # nothing to do with it.
    _CONTENT_SHA.set(body.pop("content_sha", None))
    return body


@mcp_tool(
    title="Set media alt text",
    destructive=True,  # Overwrites or clears the existing accessibility text.
    scope=SCOPE_DRAFTS,
    tool_class=ToolClass.MEDIA,
    rate_class=RateClass.WRITE,
    idempotent=True,
    extract_targets=_post_target,
)
async def update_media_alt(post_id: PostId, media_id: MediaId, alt_text: AltText = None) -> dict:
    """Set or clear (empty or null) one draft attachment's alt text, sent
    with the post. `media_id` comes from `get_draft` and must be on
    `post_id`. Drafts only. Returns the lean draft.
    """
    caller = resolve_caller()
    params = {
        "post_id": parse_uuid(post_id, "post_id"),
        "media_id": parse_uuid(media_id, "media_id"),
        "alt_text": alt_text,
    }
    return await anyio.to_thread.run_sync(media_ops.set_alt, caller, params)


@mcp_tool(
    title="Remove media from a draft",
    scope=SCOPE_DRAFTS,
    tool_class=ToolClass.MEDIA,
    rate_class=RateClass.DELETE,
    # The stored file goes for good — "there is no undo" in the docstring.
    destructive=True,
    extract_targets=_post_target,
)
async def remove_media(post_id: PostId, media_id: MediaId) -> dict:
    """Remove one attachment from a saved draft. There is no undo.

    `media_id` comes from `get_draft` (`parts[n].media[].id`) and must be on
    `post_id`; a mismatched pair is refused, not guessed at. Exactly one
    attachment per call; no tool clears a draft's media at once.

    Drafts only: a scheduled or delivered post is refused (its attachment is
    part of what was or will be delivered), as is a draft whose delivery is in
    flight. Returns the lean draft.
    """
    caller = resolve_caller()
    params = {
        "post_id": parse_uuid(post_id, "post_id"),
        "media_id": parse_uuid(media_id, "media_id"),
    }
    return await anyio.to_thread.run_sync(media_ops.remove, caller, params)
