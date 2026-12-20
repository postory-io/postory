"""Images from the chat onto a draft — the operation half of
``tools_media_chat.attach_media_from_chat``.

Two ways a file the user dropped into the chat reaches the draft, and both end
in the SAME attach every MCP media path runs (``media_ops.attach_one`` →
``services/posts/media_from_url``: sniff, caps, platform rules, quota,
``media.request_upload`` / ``confirm_upload``; no parallel insert):

1. **ChatGPT's file params.** The tool declares ``files`` in
   ``_meta["openai/fileParams"]``, and ChatGPT replaces each file the user
   attached with ``{download_url, file_id, mime_type?, file_name?}``. Each
   ``download_url`` is a short-lived link, so it is fetched at once, in order,
   through the guarded public fetch (``media_fetch.fetch_media``: SSRF guard,
   sniff, caps). One file failing does not undo the ones before it.
2. **The upload card** (``widgets`` ``media_upload``), when no file arrived:
   ``files`` absent or empty, or an item that is not a file object at all —
   ChatGPT mobile has been seen sending ``"chat_upload"``,
   ``"chat_upload://image_0"`` or a ``/mnt/data`` path instead. Such an item is
   ``file_not_received`` and the result asks for the card.

With no ``post_id`` the same two ways end in the media library
(``library_files_ops``).

One call is one draft. A draft with several accounts stores each
file once for all of them, so the attach checks it against every account's
platform rules (``media_url_rules.rule_targets``) and the card names every
account. Separate calls for several distinct drafts of one request still
share one card (``upload_tokens.claim``).

The call never says media is attached without a successful write: ``attached``
lists only rows this call stored (or found already there, ``duplicate``).
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Optional

from app.mcp import errors
from app.mcp.drafts_ops import require_editable
from app.mcp.gates import require_writer

logger = logging.getLogger(__name__)

#: Most chat files one call takes — more than any platform puts on one part.
MAX_FILES = 10

#: Wall clock after which no further file is STARTED (the tool's own timeout
#: is ``tools_media_chat.TIMEOUT_S``; one download may take up to
#: ``media_fetch.TOTAL_DEADLINE_S``, a video's upload a little more).
START_BUDGET_S = 30.0

#: What every platform takes, before its own per-part rule.
FORMATS = "Images: JPEG, PNG, GIF or WEBP up to 8 MB. Video: MP4 or MOV. Audio: MP3, M4A, WAV or OGG up to 50 MB."

def _platform_rules() -> dict[str, str]:
    from app.mcp import networks

    return {p: networks.media_rules([p]) for p in networks.publish_platforms()}


#: Each draft platform's per-part rule, from its network provider (the numbers
#: ``publish_media_preflight`` enforces).
PLATFORM_RULES = _platform_rules()

CONVERT_HINT = (
    "Convert to JPEG or PNG first (iPhone: Share > Options > Most Compatible, "
    "or screenshot it)."
)

NOT_RECEIVED = (
    "ChatGPT sent a reference to the file, not the file itself, so Postory "
    "could not read it."
)

#: The schema ChatGPT's file params fill (Apps SDK reference: a file param is
#: an object with ``download_url`` and ``file_id``). Advertised on ``files``;
#: validation is ours, in :func:`normalize_files`, so junk reaches us.
FILE_ITEM_SCHEMA = {
    "type": "object",
    "properties": {
        "download_url": {"type": "string", "maxLength": 4096},
        "file_id": {"type": "string", "maxLength": 200},
        "mime_type": {"type": "string", "maxLength": 100},
        "file_name": {"type": "string", "maxLength": 255},
    },
    "required": ["download_url", "file_id"],
}


def rule_lines(platforms) -> list[str]:
    """One rule line per distinct platform, in order, then the formats — what
    the upload card lists, only for the platforms its drafts are on."""
    from app.mcp import networks

    # A draft with no account yet reads as the first publish network's.
    first = networks.publish_platforms()[0]
    seen = list(dict.fromkeys(networks.canonical(p) or first for p in platforms)) or [first]
    return [networks.media_rules([p]) or networks.media_rules([first]) for p in seen] + [FORMATS]


def target_rule_lines(targets) -> list[str]:
    """The strictest account on each network for a file shared by all draft targets."""
    from app.mcp import networks

    caps = {}
    for target in targets:
        provider = networks.provider(target.platform)
        if provider is None:
            continue
        cap = target.max_items if target.max_items is not None else provider.media.max_items_per_part
        caps[target.platform] = min(cap, caps.get(target.platform, cap))
    lines = []
    for platform, cap in caps.items():
        provider = networks.provider(platform)
        if cap == provider.media.max_items_per_part:
            lines.append(networks.media_rules([platform]))
        else:
            lines.append(f"{provider.network_name}: {networks.media_summary(platform, cap)}.")
    return [*lines, FORMATS] if lines else rule_lines([])


def rules_for(*platforms: str) -> str:
    """The rule of each draft platform, then the formats, as one line."""
    return " ".join(rule_lines(platforms))


def normalize_files(raw: Any) -> list:
    """``files`` as a list, whatever shape arrived. Never raises.

    None, ``""`` and ``[]`` are no files. A JSON string of a list or object is
    decoded (a form client); any other string, or a lone object, is one item.
    Past :data:`MAX_FILES` items are dropped by the caller with a failure each.
    """
    if raw is None or raw == "" or raw == []:
        return []
    if isinstance(raw, str):
        text = raw.strip()
        if text[:1] in ("[", "{"):
            try:
                return normalize_files(json.loads(text))
            except ValueError:
                pass
        return [raw]
    if isinstance(raw, dict):
        return [raw]
    if isinstance(raw, (list, tuple)):
        return list(raw)
    return [raw]


def _download_url(item: Any) -> Optional[str]:
    """An https ``download_url`` of a file object, else None."""
    if not isinstance(item, dict):
        return None
    url = item.get("download_url")
    if not isinstance(url, str) or not url.strip().lower().startswith("https://"):
        return None
    return url.strip()


def _file_name(item: dict) -> Optional[str]:
    from app.services.posts.media_from_url import FILE_NAME_CAP

    name = item.get("file_name")
    return name[:FILE_NAME_CAP] if isinstance(name, str) and name.strip() else None


def _failed(index: int, exc: BaseException) -> dict:
    """``{index, code, message[, hint]}`` for one file, in chat-file words."""
    body = errors.error_body(exc)
    code = str(body.get("code") or "internal_error")
    if code == "internal_error":
        logger.error("attach_media_from_chat: a file failed", exc_info=exc,
                     extra={"failure_kind": "mcp_chat_file_error"})
    message = str(body.get("message") or "")
    hint = body.get("hint")
    if code == "not_an_image":
        message = (
            "This file is not a JPEG, PNG, GIF or WEBP image, an MP4 or MOV "
            "video or an MP3, M4A, WAV or OGG audio file. " + CONVERT_HINT
        )
        hint = None
    elif code in ("unreachable_url", "private_address", "not_a_web_url"):
        code = "download_failed"
        message = (
            "Postory could not download this file from the chat; its link may "
            "have expired."
        )
        hint = "Call attach_media_from_chat again with no files to show the upload card."
    out = {"index": index, "code": code, "message": message}
    if isinstance(hint, str) and hint:
        out["hint"] = hint
    if body.get("accounts_refusing"):
        # A draft with several accounts: which of them cannot take this file.
        out["accounts_refusing"] = body["accounts_refusing"]
    return out


def precheck(caller, post_id, part: int) -> dict:
    """Refuse before any download or card: writer, draft, nothing in flight,
    the part exists. Returns ``{post_id, platform[, handle][, accounts]}`` —
    ``accounts`` (platform, handle, label) for a draft with several."""
    from app.database import SessionLocal
    from app.services import posts as posts_service
    from app.services.posts.media_url_rules import _platform_of, rule_targets
    from app.services.posts.media_from_url import _resolve_part

    db = SessionLocal()
    try:
        user = require_writer(db, caller)
        post, connection = posts_service.get_post(db, user, post_id)
        require_editable(post)
        posts_service.refuse_if_mid_publish(db, [post.id], user.id)
        _resolve_part(post, part)
        out = {"post_id": post.id, "platform": _platform_of(db, post),
               "rule_lines": target_rule_lines(rule_targets(db, post))}
        if connection is not None and connection.platform_username:
            out["handle"] = str(connection.platform_username)[:100]
        accounts = draft_accounts_of(db, post)
        if accounts:
            out["accounts"] = accounts
        return out
    finally:
        db.close()


def draft_accounts_of(db, post) -> Optional[list]:
    """``[{platform, handle, label}]`` of a draft with several accounts,
    primary first; None for a draft with one."""
    from app.mcp import draft_accounts
    from app.mcp.default_account import label_for

    if not draft_accounts.is_multi(post):
        return None
    targets = draft_accounts.current_targets(db, post)
    if len(targets) < 2:
        return None
    return [
        {"platform": c.platform,
         "handle": str(c.platform_username)[:100] if c.platform_username else None,
         "label": label_for(c.platform, c.platform_username)}
        for c in targets
    ]


def attach_chat_files(caller, post_id, part: int, raw_files: Any) -> dict:
    """Attach each chat file in order to the draft part; say what landed,
    what did not, and whether the upload card is needed. ``content_shas`` is
    for the audit row and is popped by the surface."""
    draft = precheck(caller, post_id, part)
    items = normalize_files(raw_files)
    attached, failed, shas, draft_body = _attach_files(
        caller, post_id, part, items, time.monotonic()
    )
    asked = bool(items)
    shared = _join_open_card(caller, post_id, part) if needs_card(asked, failed) else None
    return result_body(
        post_id=post_id, part=part, platform=draft["platform"], attached=attached,
        failed=failed, draft=draft_body, shas=shas, asked=asked, shared=shared,
        handle=draft.get("handle"), accounts=draft.get("accounts"), lines=draft.get("rule_lines"),
    )


def refuse_item(index: int, item: Any, started: float) -> Optional[dict]:
    """Why one chat file is not even started (too many, no file came, out of time), or None."""
    if index >= MAX_FILES:
        return {"index": index, "code": "too_many_files", "message": f"At most {MAX_FILES} files per call."}
    if _download_url(item) is None:
        return {"index": index, "code": "file_not_received", "message": NOT_RECEIVED}
    if time.monotonic() - started > START_BUDGET_S:
        return {"index": index, "code": "not_attempted", "message": "Not attempted: this call ran out of time.",
                "hint": "Call again with this file."}
    return None


def _attach_files(caller, post_id, part: int, items: list, started: float) -> tuple:
    """The chat files onto one draft part: (attached, failed, shas, draft)."""
    from app.mcp.media_ops import attach_one

    attached: list[dict] = []
    failed: list[dict] = []
    shas: list[str] = []
    draft = None
    for index, item in enumerate(items):
        refusal = refuse_item(index, item, started)
        if refusal is not None:
            failed.append(refusal)
            continue
        try:
            body = attach_one(caller, post_id=post_id, part=part,
                              file_name=_file_name(item), url=_download_url(item))
        except Exception as exc:  # noqa: BLE001 — one file never undoes the rest
            failed.append(_failed(index, exc))
            continue
        if body.get("content_sha"):
            shas.append(body["content_sha"])
        attached.append(body["media"])
        draft = body.get("draft")
    return attached, failed, shas, draft


def needs_card(asked: bool, failed: list) -> bool:
    """The card must collect the files: none were passed, or one arrived as a
    reference, not a file."""
    return not asked or any(f["code"] == "file_not_received" for f in failed)


def _join_open_card(caller, post_id, part: int) -> Optional[dict]:
    """The card another call of this request already shows, now covering this
    draft part too — or None, and this call shows its own
    (``upload_tokens.claim``). Redis down: its own card."""
    from app.mcp import upload_tokens

    try:
        return upload_tokens.claim(user_id=caller.user_id, grant_id=caller.grant_id,
                                   post_id=post_id, part=part)
    except Exception:  # noqa: BLE001 — one card per call, as before
        logger.warning("attach_media_from_chat: card claim failed", exc_info=True)
        return None


#: What the model says on ``awaiting_upload``, and what it never asks.
SAY_ONCE = (
    "Tell the user in one sentence to add the file in the card above; the "
    "card confirms when it lands. A file you made, or one your own shell can "
    "open, you send yourself with upload_media, with no card; only if that "
    "failed, say to download it first and add it in the card, and that the "
    "post goes out without it until then. Do not ask them to say "
    "or send anything when done. Nothing from the card is attached until "
    "get_draft lists it."
)

#: ``SAY_ONCE`` for a client that draws no card (``card_host``): no upload
#: card shows, so the file goes on the draft's own page.
SAY_NO_CARD = (
    "A file your own shell can open: send it yourself with upload_media, then "
    "attach_media_from_library. Else tell the user in one sentence to add the file on the draft's page "
    "(draft.url). Do not ask them to say or send anything when done. "
    "Nothing is attached until get_draft lists it."
)


def result_body(*, post_id, part, platform, attached, failed, draft, shas, asked,
                shared: Optional[dict] = None, handle: Optional[str] = None,
                accounts: Optional[list] = None, lines: Optional[list[str]] = None) -> dict:
    """The model's answer. ``upload_card`` is true when this result shows the
    card; ``shared`` (the holder ``upload_tokens.claim`` joined) means another
    call of this request shows the one card that covers this part too.
    ``accounts`` (a draft with several) name every account the file is for;
    the card lists them and one rule line per platform."""
    card = needs_card(asked, failed)
    if card:
        status = "awaiting_upload"
    elif attached and failed:
        status = "partial"
    elif attached:
        status = "attached"
    else:
        status = "failed"
    body: dict = {
        "status": status,
        "post_id": str(post_id),
        "part": part,
        "platform": platform,
    }
    if handle:
        body["handle"] = handle
    if accounts:
        body["accounts"] = accounts
    if attached:
        body["attached"] = attached
    if failed:
        body["failed"] = failed
    if draft is not None:
        body["draft"] = draft
    if card:
        body["rule_lines"] = lines or rule_lines(a["platform"] for a in accounts or [{"platform": platform}])
        rules = " ".join(body["rule_lines"])
    if card and shared:
        body["upload_card"] = False
        body["upload_card_in_other_call"] = True
        body["upload_card_post_id"] = str(shared.get("post"))
        body["rules"] = rules
        if str(shared.get("post")) == str(post_id):
            body["message"] = (
                "The upload card for this part is already shown by an earlier "
                "call; files added there attach to this part. Say nothing more "
                "about it. Nothing from the card is attached until get_draft lists it."
            )
        else:
            body["message"] = (
                "The upload card of another attach_media_from_chat call of this "
                "request (post upload_card_post_id) covers this draft too, under "
                "its platform's rules. One sentence about that card covers every "
                "draft; do not ask again or ask the user to send anything. "
                "Nothing from the card is attached until get_draft lists it."
            )
    elif card:
        body["upload_card"] = True
        body["rules"] = rules
        body["message"] = (
            "The upload card is shown; one image added there lands on the draft"
            + (", for every account of it. " if accounts else ". ")
            + SAY_ONCE
        )
    elif status == "failed":
        body["message"] = "Nothing was attached; each file's reason is in failed."
    body["content_shas"] = shas
    return body
