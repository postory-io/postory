"""MCP tool: images the user put in the chat, onto a saved draft — or, with no
``post_id``, into the media library (``library_files_ops``).

``attach_media_from_chat`` is the SURFACE (schema, docstring, parsing); the
work is ``mcp/media_chat_ops.py``, which ends in the one attach every media
path runs (``media_ops.attach_one``). Two routes in one tool:

* **ChatGPT's file params** — ``_meta["openai/fileParams"] = ["files"]`` makes
  ChatGPT pass each attached file as ``{download_url, file_id, ...}``.
  ``files`` is typed ``Any`` with the object schema ADVERTISED on top
  (``Field(json_schema_extra=...)``): ChatGPT mobile sometimes sends a string
  instead of the object, and pydantic must not refuse that before our code can
  answer ``file_not_received`` and fall back to the card.
* **The upload card** (``widgets`` ``media_upload``, display-only on this
  mutating tool) — for Claude, and for ChatGPT when no file arrived. The card
  uploads straight to ``/api/mcp/uploads`` with a token minted for this draft
  part (``mcp/upload_tokens.py``); the token rides only the result ``_meta``.
  One post for X, Threads and Bluesky is ONE draft, so one call
  and one card; the file is stored once and must suit every account.
  Separate calls for several distinct drafts still share ONE card:
  a call for another draft inside the first one's window joins its
  targets and shows only a plain stub. ``also_post_ids`` (when that
  post was three drafts) is accepted and ignored (``errors.HIDDEN_PARAMS``).

**The MEDIA budget** (shared with ``attach_media_from_url``) is the tool's
own, not the wrapper's (``rate_class=NONE``, as the bulk apply tools): a call
that passes files is charged one unit up front, as every MEDIA call was; a
call that only shows or joins the card is checked, never charged — the card
charges each upload that stores a new file (``upload_card_ops``). Three drafts
of one request used to spend three units before any image existed, and at
the day's last unit a card was drawn that could not upload.

``create_draft`` takes no file parameter on purpose: Make, Zapier and n8n
render every parameter as a form field.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Annotated, Any

import anyio.to_thread
from pydantic import Field

from app.mcp import audit, card_host, library_files_ops, media_chat_ops
from app.mcp.auth import resolve_caller
from app.mcp.common import parse_uuid
from app.mcp.registry import (
    SCOPE_DRAFTS,
    RateClass,
    ToolClass,
    default_args_summary,
    mcp_tool,
)
from app.mcp.tools_media import LibraryFolder, OptionalPostId, Part, _post_target

#: Several downloads in one call: more than the MEDIA class's 30 s. The ops
#: stop STARTING files after ``media_chat_ops.START_BUDGET_S``.
TIMEOUT_S = 60.0

def _files_schema(schema: dict) -> None:
    """What ChatGPT fills (``media_chat_ops.FILE_ITEM_SCHEMA``), published as
    the nullable array pydantic would give ``Optional[list[...]]``, so the
    advertised schema (``advertised_schema``) collapses it to a plain array
    with no ``default: null``. The Python type stays ``Any`` so a string item
    reaches ``normalize_files``."""
    schema.clear()
    schema["anyOf"] = [
        {
            "type": "array",
            "maxItems": media_chat_ops.MAX_FILES,
            "items": media_chat_ops.FILE_ITEM_SCHEMA,
        },
        {"type": "null"},
    ]


ChatFiles = Annotated[Any, Field(json_schema_extra=_files_schema)]

#: The sha256 of each stored file, for the audit row (``tools_media``'s
#: ``_CONTENT_SHA`` explains the ContextVar).
_CONTENT_SHAS: ContextVar[tuple] = ContextVar("mcp_chat_media_shas", default=())


def _chat_args_summary(kwargs: dict) -> dict:
    """``files`` becomes a count and the bytes' hashes: a ``download_url`` is
    a signed link to the user's file and never enters the trail."""
    out = default_args_summary({k: v for k, v in kwargs.items() if k != "files"})
    out["files_count"] = len(media_chat_ops.normalize_files(kwargs.get("files")))
    shas = _CONTENT_SHAS.get()
    if shas:
        out["content_shas"] = list(shas)
    return audit.summarize(**out)


def _chat_result_summary(result: Any) -> dict:
    if not isinstance(result, dict):
        return {}
    return {
        "status": result.get("status"),
        "attached_count": len(result.get("attached") or []),
        "failed_count": len(result.get("failed") or []),
    }


@mcp_tool(
    title="Attach images from the chat",
    scope=SCOPE_DRAFTS,
    tool_class=ToolClass.MEDIA,
    # Charged in the body (module docstring): files up front, the card never.
    rate_class=RateClass.NONE,
    timeout_s=TIMEOUT_S,
    # It downloads the chat host's file links.
    open_world=True,
    summarize_args=_chat_args_summary,
    summarize_result=_chat_result_summary,
    extract_targets=_post_target,
    meta={"openai/fileParams": ["files"]},
)
async def attach_media_from_chat(
    post_id: OptionalPostId = None,
    part: Part = 1,
    files: ChatFiles = None,
    folder: LibraryFolder = None,
    # Hidden (`errors.HIDDEN_PARAMS`): a cached catalog may still send it.
    also_post_ids: Any = None,
) -> dict:
    """Attach images, videos or audio files the user put in this chat to a saved draft, or save them to the media library.

    `post_id`: onto that draft, right after `create_draft` for a file the user added
    in this chat. One call per draft. No `post_id`: into the library (`folder`), for a file to make an
    AI image or video from, change or upscale: each `attached` has the
    `asset_id` those tools take. `files`: this chat's files, where the app passes them (not a
    screenshot it only reads facts from); else no `files`: a free upload card shows. A draft with several accounts holds one file for all;
    `accounts_refusing` names any that cannot take it.

    `status`: `attached`, `partial` (`attached` and `failed` with reasons),
    `failed`, or `awaiting_upload` (card shown): the user adds the file in the card,
    which confirms it there; it is on the draft once `attached` or `get_draft` lists it. `duplicate`: already there.

    A file your own shell can open (on disk, or one you made): `upload_media`, not this.

    {media_rules} Images JPEG, PNG, GIF or WEBP up to 8 MB; video MP4 or
    MOV; audio MP3, M4A, WAV or OGG up to 50 MB; HEIC refused (convert to JPEG or PNG).

    `part`: 1-based, must exist (`update_draft` adds parts). Drafts only.
    """
    caller = resolve_caller()
    _CONTENT_SHAS.set(())
    post = parse_uuid(post_id, "post_id") if post_id else None
    await anyio.to_thread.run_sync(_spend, caller.user_id, files)
    if post is None:
        body = await anyio.to_thread.run_sync(library_files_ops.save_chat_files, caller, folder, files)
    else:
        body = await anyio.to_thread.run_sync(
            media_chat_ops.attach_chat_files, caller, post, int(part), files,
        )
    # Popped, never returned: the hashes are for the audit trail only.
    _CONTENT_SHAS.set(tuple(body.pop("content_shas", None) or ()))
    if body.get("status") == "awaiting_upload" and await card_host.tool_client_renders_cards() is False:
        body["message"] = media_chat_ops.SAY_NO_CARD if post else library_files_ops.SAY_NO_CARD
    return body


def _spend(user_id, files) -> None:
    """One MEDIA unit for a call with files (refused or not, as the wrapper's
    ``take``); a card-only call is only checked."""
    from app.mcp import ratelimit

    if media_chat_ops.normalize_files(files):
        ratelimit.take(user_id, RateClass.MEDIA)
    else:
        ratelimit.check(user_id, RateClass.MEDIA)


__all__ = ["attach_media_from_chat", "ChatFiles", "TIMEOUT_S"]
