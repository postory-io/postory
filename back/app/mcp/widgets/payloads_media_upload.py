"""The upload card's payload (``attach_media_from_chat`` → ``media_upload``).

Same allowlist rule as every card (``payloads.py``): only what the card draws.
One thing no other card carries, and the reason this builder is its own module:
the **upload credential** — ``upload.url`` (Postory's own
``/api/mcp/uploads``) and ``upload.token`` (``mcp/upload_tokens.py``, one draft
part, one hour). It is minted HERE, on the way out of the call, from the
verified caller of this request, so it exists only in the result ``_meta``:
never in the tool's dict (``content``, the call log) and never in the audit
row. A token that cannot be minted (Redis down) gives the card its
``unavailable`` state, never a broken upload.

The token is minted only when the result asks for the card
(``upload_card: true``); an all-attached result draws the done state with no
token at all. When the call holds its request's card window
(``upload_tokens.claim``) the token names that card, so the drafts
that join it later are its targets too. A result whose card another call shows
(``upload_card_in_other_call``) gets the ``shared`` state: no token, nothing
to upload with — the host still mounts the tool's card (it draws one per
call of a tool with a card, whatever the result says), which then draws one
plain line pointing at the other card. The payload names the draft
(``targets``: platform, name, handle) and, for a draft with several accounts,
each account under ``accounts``, with one rule line per platform
(``rule_lines``), so the card names them before its first read.
"""

from __future__ import annotations

import logging
from typing import Optional

from app.mcp.widgets.payload_common import PAYLOAD_VERSION, _str
from app.mcp.widgets.build import csp_allows

logger = logging.getLogger(__name__)

#: Where the card uploads, under ``settings.mcp_public_origin`` — the one
#: origin its CSP may connect to (``build.connect_domains``).
UPLOAD_PATH = "/api/mcp/uploads"

#: What one attached row shows.
ATTACHED_KEYS = ("id", "type", "mime_type", "size_bytes", "file_name", "url", "duplicate")


def upload_url() -> str:
    from app.config import settings

    return f"{settings.mcp_public_origin.rstrip('/')}{UPLOAD_PATH}"


def attached_item(media: dict) -> dict:
    """One landed file. ``url`` only on an origin the card's CSP loads."""
    url = media.get("url")
    row = {
        "id": _str(media.get("id"), 36),
        "type": _str(media.get("type"), 10),
        "mime_type": _str(media.get("mime_type"), 40),
        "size_bytes": media.get("size_bytes") if type(media.get("size_bytes")) is int else None,
        "file_name": _str(media.get("file_name"), 120),
        "url": url if isinstance(url, str) and csp_allows(url) else None,
    }
    if media.get("duplicate") is True:
        row["duplicate"] = True
    return {k: v for k, v in row.items() if v is not None}


def _failed_item(item: dict) -> dict:
    """Our own refusal text (``media_chat_ops._failed``), never user content."""
    return {
        "index": item.get("index") if type(item.get("index")) is int else None,
        "code": _str(item.get("code"), 48),
        "message": _str(item.get("message"), 400),
    }


def _mint(post_id: Optional[str], part: int, folder: Optional[str] = None) -> Optional[dict]:
    """The card's upload credential for this request's caller, or None; with no
    ``post_id``, for the user's media library (``folder``)."""
    from app.mcp import upload_tokens
    from app.mcp.auth import resolve_caller

    try:
        caller = resolve_caller()
        if post_id is None:
            token = upload_tokens.mint(user_id=caller.user_id, grant_id=caller.grant_id, client_id=caller.client_id,
                                       library=True, folder=folder)
            return {"url": upload_url(), "token": token, "expires_in": upload_tokens.TOKEN_TTL_SECONDS}
        try:
            card_id = upload_tokens.held_card(user_id=caller.user_id, grant_id=caller.grant_id,
                                              post_id=post_id, part=part)
        except Exception:  # noqa: BLE001 — a one-draft card, as before
            logger.warning("upload card: could not read the card window", exc_info=True)
            card_id = None
        token = upload_tokens.mint(
            user_id=caller.user_id, grant_id=caller.grant_id,
            client_id=caller.client_id, post_id=post_id, part=part, card_id=card_id,
        )
    except Exception:  # noqa: BLE001 — the card shows "unavailable"
        logger.error("upload card: could not mint an upload token", exc_info=True,
                     extra={"failure_kind": "mcp_upload_token_mint"})
        return None
    return {"url": upload_url(), "token": token, "expires_in": upload_tokens.TOKEN_TTL_SECONDS}


def _target(item: dict) -> dict:
    """The draft the card names: platform, its display name, the handle, and
    each account of a draft with several (``upload_card_ops.card_account``)."""
    from app.mcp.accounts import platform_name
    from app.mcp.upload_card_ops import card_account

    from app.mcp import networks

    # No account yet: the registry's first network (``rule_lines`` reads it so).
    platform = _str(item.get("platform"), 40) or networks.publish_platforms()[0]
    row = {"platform": platform, "label": platform_name(platform),
           "handle": _str(item.get("handle"), 100), "part": item.get("part")}
    accounts = [
        card_account({"platform": _str(a.get("platform"), 40), "handle": _str(a.get("handle"), 100)})
        for a in item.get("accounts") or [] if isinstance(a, dict)
    ]
    if len(accounts) > 1:
        row["accounts"] = accounts
    return {k: v for k, v in row.items() if v is not None}


def _library_payload(body: dict) -> dict:
    """The card of a call with no draft: the files go to the media library."""
    from app.mcp.library_files_ops import card_item

    waiting = body.get("upload_card") is True
    upload = _mint(None, 1, _str(body.get("folder"), 100)) if waiting else None
    payload = {
        "v": PAYLOAD_VERSION, "widget": "media_upload", "library": True, "part": 1, "targets": [],
        "folder": _str(body.get("folder"), 100),
        "rules": _str(body.get("rules"), 300), "rule_lines": body.get("rule_lines"),
        "attached": [card_item(m) for m in body.get("attached") or [] if isinstance(m, dict) and m.get("asset_id")],
        "failed": [_failed_item(f) for f in body.get("failed") or [] if isinstance(f, dict)],
        "state": ("waiting" if upload else "unavailable") if waiting else "done", "upload": upload,
    }
    return {k: v for k, v in payload.items() if v is not None}


def media_upload_payload(tool: str, body: dict, arguments: Optional[dict]) -> dict:
    """``attach_media_from_chat`` → the upload card."""
    from app.mcp.media_chat_ops import rule_lines

    if body.get("destination") == "library":
        return _library_payload(body)

    attached = [attached_item(m) for m in body.get("attached") or [] if isinstance(m, dict)]
    failed = [_failed_item(f) for f in body.get("failed") or [] if isinstance(f, dict)]
    part = body.get("part") if type(body.get("part")) is int else 1
    post_id = _str(body.get("post_id"), 36)
    target = _target(body)
    platforms = [a["platform"] for a in target.get("accounts") or [target]]
    payload: dict = {
        "v": PAYLOAD_VERSION,
        "widget": "media_upload",
        "post_id": post_id,
        "part": part,
        "platform": target["platform"] if _str(body.get("platform"), 40) is None else _str(body.get("platform"), 40),
        "rules": _str(body.get("rules"), 300),
        "rule_lines": body.get("rule_lines") or rule_lines(platforms),
        "targets": [target],
        "attached": attached,
        "failed": failed,
    }
    if body.get("upload_card") is True:
        upload = _mint(post_id, part) if post_id else None
        payload["state"] = "waiting" if upload else "unavailable"
        if upload:
            payload["upload"] = upload
    elif body.get("upload_card_in_other_call") is True:
        payload["state"] = "shared"
    else:
        payload["state"] = "done"
    return {k: v for k, v in payload.items() if v is not None}


BUILDERS = {"attach_media_from_chat": media_upload_payload}

__all__ = ["ATTACHED_KEYS", "BUILDERS", "UPLOAD_PATH", "attached_item", "media_upload_payload", "upload_url"]
