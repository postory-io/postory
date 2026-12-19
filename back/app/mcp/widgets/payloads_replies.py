"""The reply cards' payloads — replies to you, your replies, replies to send.

Same allowlist rules as ``payloads.py`` (its docstring): only what the card
draws, key by key; third-party text capped, never marked up (the card sets
``textContent``); a link kept only where it lands on X, Threads or Bluesky
(``_post_link``; ``platform`` names which) or on our
own page, rebuilt from a validated id (``links``).

* ``received_replies`` — ``list_received_replies`` (Unanswered/All chip, Load
  more) and ``get_replies_to_answer`` (the batch the model drafts for: no
  controls, and its ``examples`` never reach the card).
* ``my_replies`` — ``list_replies`` (Load more), ``search_replies`` and
  ``search_replies_by_parent`` (grouped under each parent, "+N more").
* ``reply_answers`` — ``answer_replies``, display-only. Call 1 is the plan (the
  answers, when each goes, refused lines); call 2 is the outcome. The token and
  the approval URL never pass: the card gets ``approval_required`` and a
  ``links.approve`` REBUILT by :func:`_approve_link` from the proposal id, and
  only for our own origin, the exact approval path and a real proposal id.
  A refused line carries its preflight issues' own short messages (Postory's
  words, capped) and ``reconnect`` when an issue's CODE is a reconnect code;
  the card's "Reconnect" link is then ``links.reconnect``, rebuilt here as
  ``links.accounts_url()`` — never the answer's ``reconnect_url``.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Optional
from urllib.parse import parse_qs, urlsplit

from app.mcp import links, networks
from app.mcp.reconnect import RECONNECT_CODES
from app.mcp.common import cap_text
from app.mcp.widgets import payload_faces
from app.mcp.widgets.payload_common import (
    PAYLOAD_VERSION,
    _acting_platform,
    _args,
    _compact,
    _freshness,
    _import_needed,
    _importing,
    _int,
    _link_platform,
    _num,
    _post_link,
    _social_handle,
    _snowflake,
    _str,
    _selection,
    _x_link,
)

#: Caps on third-party and product text (plan Step 2).
TEXT_CAP = 1000
NAME_CAP = 100
NOTE_CAP = 600
#: A batch total above this is not a price a card should repeat (ten replies
#: at any real per-delivery price stay far below it).
CREDITS_CAP = 100_000

#: ``confirm_store.mint_proposal``: ``secrets.token_urlsafe(32)`` — 43 chars.
_PROPOSAL = re.compile(r"^[A-Za-z0-9_-]{43}$")
_APPROVE_PATH = "/ai-apps/approve"

_REPLY_METRICS = ("likes", "reposts", "replies", "quotes", "views")

#: The allowlists — the tests read these.
RECEIVED_ITEM_KEYS = (
    "id", "text", "posted_at", "permalink", "platform", "reply_url", "author", "metrics",
    "in_reply_to", "answered", "my_answer", "low_quality", "unavailable", "similarity", "text_truncated",
    "owner",
)
MY_REPLY_ITEM_KEYS = (
    "id", "text", "created_at", "permalink", "platform", "metrics", "similarity", "is_nested",
    "is_self_thread", "parent", "handle", "name", "avatar_url",
)
ANSWER_LINE_KEYS = (
    "index", "will_send", "reply_to", "parts", "offset_seconds", "error",
)
#: A line's ``error``: the refusal's code and message, its first issues.
ERROR_KEYS = ("code", "message", "issues", "reconnect")
#: A refusal lists at most this many of its preflight issues.
ISSUES_CAP = 3
RESULT_LINE_KEYS = (
    "index", "ok", "kind", "status", "scheduled_at", "permalink", "platform", "error",
    "needs_reconnect", "reply_to", "parts",
)


def _text(value: Any, cap: int = TEXT_CAP) -> str:
    """Post text within ``cap``, cut on a sentence or word and marked."""
    return cap_text(value, cap) if isinstance(value, str) else ""


def _metrics(block: Any) -> dict:
    block = block if isinstance(block, dict) else {}
    return {k: block[k] for k in _REPLY_METRICS if _int(block.get(k)) is not None}


def _reply_url(item: dict) -> Optional[str]:
    """Where the user answers this reply: the tool's own ``reply_url`` (X's
    intent link, or the Threads/Bluesky reply page), else on X derived from a
    snowflake id with the tool's own helper."""
    given = _post_link(item.get("reply_url"))
    if given:
        return given
    permalink = _post_link(item.get("permalink"))
    linked = _link_platform(permalink)
    if linked and linked != "x":
        return permalink  # not X (no intent composer): answered on the reply's own page
    from app.mcp.reply_prep_ops import reply_url_for

    status_id = _snowflake(item.get("id"))
    return _x_link(reply_url_for(status_id)) if status_id else None


def _received_item(item: dict) -> dict:
    author = item.get("author") if isinstance(item.get("author"), dict) else {}
    parent = item.get("in_reply_to") if isinstance(item.get("in_reply_to"), dict) else {}
    answer = item.get("my_answer") if isinstance(item.get("my_answer"), dict) else None
    permalink = _post_link(item.get("permalink"))
    platform = _link_platform(permalink)
    row: dict = {
        "id": _str(item.get("id"), 100),
        "text": _text(item.get("text")),
        "posted_at": _str(item.get("posted_at")),
        "permalink": permalink,
        "platform": platform,
        "reply_url": _reply_url(item),
        "author": _compact({
            "username": _social_handle(author.get("username"), platform),
            "display_name": _str(author.get("display_name"), NAME_CAP),
            "followers": _int(author.get("followers")),
            "verified": True if author.get("verified") is True else None,
        }),
        "metrics": _metrics(item.get("metrics")),
        "in_reply_to": _compact({
            "text": _text(parent.get("text")) or None,
            "kind": _str(parent.get("kind"), 20),
            "posted_at": _str(parent.get("posted_at")),
        }),
        "similarity": _num(item.get("similarity"), 3),
    }
    for key in ("answered", "low_quality", "unavailable", "text_truncated"):
        if item.get(key) is True:
            row[key] = True
    if answer is not None:
        row["my_answer"] = _compact({
            "text": _text(answer.get("text")) or None,
            "posted_at": _str(answer.get("posted_at")),
            "permalink": _post_link(answer.get("permalink")),
        })
    row["owner"] = _owner(item)
    return _compact(row)


def _owner(item: dict) -> Optional[dict]:
    """The user's account a row of a read over several accounts sits on."""
    known = networks.provider(item.get("platform")) if item.get("connection_id") else None
    handle = _str(item.get("handle"), 64)
    if known is None or not handle:
        return None
    return {"platform": known.platform, "handle": handle, **payload_faces.row_face(item)}


def received_payload(tool: str, body: dict, arguments: Optional[dict]) -> dict:
    """``list_received_replies`` / ``get_replies_to_answer`` → "Replies to you"."""
    items = body.get("items") if isinstance(body.get("items"), list) else []
    args = _args(tool, arguments)
    payload: dict = {
        "v": PAYLOAD_VERSION,
        "widget": "received_replies",
        "tool": tool,
        "args": args,
        "account": payload_faces.account_face(body, arguments),
        "items": [_received_item(i) for i in items if isinstance(i, dict)],
        "has_more": bool(body.get("has_more")),
        "freshness": _freshness(body),
        "import_needed": _import_needed(body),
        "importing": _importing(body),
        # The tool's own default (``unanswered_only: bool = True``).
        "unanswered_only": args.get("unanswered_only", True) is not False,
        # Only the listing is the card's to page and filter; the drafting batch
        # is the model's working set.
        "controls": tool == "list_received_replies",
    }
    selected = _selection(body)
    if selected:
        payload["selection"] = selected
    if isinstance(body.get("accounts"), list) and len(body["accounts"]) > 1:
        payload["accounts"] = len(body["accounts"])
    if isinstance(body.get("next_cursor"), str):
        payload["next_cursor"] = body["next_cursor"]
    if _int(body.get("total")) is not None:
        payload["total"] = body["total"]
    if _int(body.get("unanswered_total")) is not None:
        payload["unanswered_total"] = body["unanswered_total"]
    return payload


def _parent(block: Any, platform: Optional[str] = None) -> dict:
    block = block if isinstance(block, dict) else {}
    return _compact({
        "text": _text(block.get("text")) or None,
        "author_username": _social_handle(block.get("author_username"), platform),
        "author_display_name": _str(block.get("author_display_name"), NAME_CAP),
        "created_at": _str(block.get("timestamp")),
        "text_truncated": True if block.get("text_truncated") is True else None,
    })


def _my_reply(item: dict, owner: Optional[dict] = None) -> dict:
    """``owner``: the parent group a reply sits in, on a read over every
    account (each hit, or each parent group, names its
    account — handle, network and face)."""
    owner = owner if isinstance(owner, dict) else {}
    metrics = {k: item[k] for k in _REPLY_METRICS if _int(item.get(k)) is not None}
    permalink = _post_link(item.get("permalink"))
    known = networks.provider(item.get("platform") or owner.get("platform"))
    platform = _link_platform(permalink) or (known.platform if known else None)
    row: dict = {
        "id": _str(item.get("id"), 100),
        "text": _text(item.get("text")),
        "created_at": _str(item.get("timestamp")),
        "permalink": permalink,
        "platform": platform,
        "metrics": metrics,
        "similarity": _num(item.get("similarity"), 3),
        "parent": _parent(item.get("parent"), platform) or None,
        "handle": _str(item.get("handle") or owner.get("handle"), 64),
    }
    for key in ("is_nested", "is_self_thread"):
        if item.get(key) is True:
            row[key] = True
    row.update(payload_faces.row_face(item if item.get("connection_id") else owner))
    return _compact(row)


def _group(entry: dict, platform: Optional[str]) -> dict:
    own = networks.provider(entry.get("platform"))  # a group of a read over every account
    platform = own.platform if own else platform
    replies = entry.get("replies") if isinstance(entry.get("replies"), list) else []
    rows = [_my_reply(r, entry) for r in replies if isinstance(r, dict)]
    total = _int(entry.get("replies_total"))
    return _compact({
        "parent": _parent(entry.get("parent"), platform),
        "similarity": _num(entry.get("similarity"), 3),
        "replies": rows,
        "more": max(total - len(rows), 0) if total is not None else None,
    })


def my_replies_payload(tool: str, body: dict, arguments: Optional[dict]) -> dict:
    """``list_replies`` / ``search_replies`` / ``search_replies_by_parent`` →
    "Your replies"."""
    items = body.get("items") if isinstance(body.get("items"), list) else []
    payload: dict = {
        "v": PAYLOAD_VERSION,
        "widget": "my_replies",
        "tool": tool,
        "args": _args(tool, arguments),
        "account": payload_faces.account_face(body, arguments),
        "has_more": bool(body.get("has_more")),
        "freshness": _freshness(body),
        "import_needed": _import_needed(body),
        "importing": _importing(body),
    }
    acting = body.get("acting_as")
    # A network whose posts carry no view count (its registry entry: Bluesky).
    if (isinstance(acting, dict) and not networks.has_views(_acting_platform(body))) or any(
        isinstance(i, dict) and i.get("views_available") is False for i in items
    ):
        payload["views_available"] = False
    if tool == "search_replies_by_parent":
        payload["groups"] = [_group(i, _acting_platform(body)) for i in items if isinstance(i, dict)]
    else:
        payload["items"] = [_my_reply(i) for i in items if isinstance(i, dict)]
    if isinstance(body.get("next_cursor"), str):
        payload["next_cursor"] = body["next_cursor"]
    if _int(body.get("total")) is not None:
        payload["total"] = body["total"]
    if body.get("limit_reached") is True:
        payload["limit_reached"] = True
    if _str(body.get("coverage_note"), NOTE_CAP):
        payload["coverage_note"] = _str(body.get("coverage_note"), NOTE_CAP)
    return payload


def _approve_link(url: Any) -> Optional[str]:
    """``links.approval_url(pid)`` when ``url`` is OUR approval page for a real
    proposal id, else None. Rebuilt, never copied (plan decision 4b)."""
    if not isinstance(url, str) or "\\" in url or any(c.isspace() for c in url):
        return None
    parts, ours = urlsplit(url), urlsplit(links.approval_url("_"))
    if (parts.scheme, parts.netloc) != (ours.scheme, ours.netloc) or parts.path != _APPROVE_PATH:
        return None
    if parts.fragment or "@" in parts.netloc:
        return None
    values = parse_qs(parts.query, keep_blank_values=True)
    if set(values) != {"proposal"} or len(values["proposal"]) != 1:
        return None
    proposal = values["proposal"][0]
    return links.approval_url(proposal) if _PROPOSAL.match(proposal) else None


def _error(block: Any) -> Optional[dict]:
    """A refusal as the card writes it: its code and message, the preflight
    issues' own messages (why it was refused — "Reconnect @me before
    publishing"), and ``reconnect`` when a code says the account needs it."""
    if not isinstance(block, dict):
        return None
    issues = [
        _compact({"code": _str(i.get("code"), 64), "message": _str(i.get("message"), NOTE_CAP)})
        for i in (block.get("issues") if isinstance(block.get("issues"), list) else [])[:ISSUES_CAP]
        if isinstance(i, dict)
    ]
    issues = [i for i in issues if i.get("message")]
    codes = {block.get("code"), *(i.get("code") for i in issues)}
    return _compact({
        "code": _str(block.get("code"), 64),
        "message": _str(block.get("message"), NOTE_CAP),
        "issues": issues or None,
        "reconnect": True if codes & RECONNECT_CODES else None,
    }) or None


def _ref_author(ref: Any) -> Optional[str]:
    """The reply's author from its own link (its network's registry entry's
    ``post_author_path``: ``x.com/<who>/status/…``, ``threads.com/@<who>/post/…``,
    ``bsky.app/profile/<who>/post/…``), when a refused line has no preview to
    name them; a bare id or a DID names no one."""
    link = _post_link(ref)
    platform = _link_platform(link)
    found = networks.provider(platform)
    if not link or found is None or not found.post_author_path:
        return None
    match = re.match(found.post_author_path, urlsplit(link).path)
    return _social_handle(match.group(1), platform) if match else None


def _preview_fields(line: dict, platform: Optional[str]) -> dict:
    preview = line.get("preview") if isinstance(line.get("preview"), dict) else {}
    target = preview.get("reply_to") if isinstance(preview.get("reply_to"), dict) else {}
    parts = preview.get("parts") if isinstance(preview.get("parts"), list) else []
    return _compact({
        "reply_to": _compact({
            "author": _social_handle(target.get("author"), platform),
            "text": _text(target.get("text")) or None,
        }) or None,
        "parts": [
            _compact({"text": _text(p.get("text")), "chars": _int(p.get("chars"))})
            for p in parts if isinstance(p, dict)
        ] or None,
    })


def _plan_line(line: dict, platform: Optional[str]) -> dict:
    preview = _preview_fields(line, platform)
    if "reply_to" not in preview:
        # A refused line has no preview: its reply is named only by the ref
        # the model passed. A link still says whose it is.
        author = _ref_author(line.get("reply_to"))
        if author:
            preview["reply_to"] = {"author": author}
    return _compact({
        "index": _int(line.get("index")),
        "will_send": line.get("will_send") is True,
        **preview,
        "offset_seconds": _int(line.get("offset_seconds")),
        "error": _error(line.get("error")),
    })


def _result_line(line: dict, platform: Optional[str]) -> dict:
    permalink = _post_link(line.get("permalink"))
    last_error = _str(line.get("last_error"), NOTE_CAP)
    return _compact({
        "index": _int(line.get("index")),
        "ok": line.get("ok") is True,
        "kind": _str(line.get("kind"), 20),
        "status": _str(line.get("status"), 20),
        "scheduled_at": _str(line.get("scheduled_at")),
        "permalink": permalink,
        "platform": _link_platform(permalink),
        "error": _error(line.get("error")) or ({"message": last_error} if last_error else None),
        "needs_reconnect": True if line.get("needs_reconnect") is True else None,
        **_preview_fields(line, platform),
    })


def answers_payload(tool: str, body: dict, arguments: Optional[dict]) -> dict:
    """``answer_replies`` → "Replies to send": the plan (call 1) or the outcome
    (call 2). Display-only — nothing here can be spent or replayed."""
    payload: dict = {
        "v": PAYLOAD_VERSION,
        "widget": "reply_answers",
        "tool": tool,
        "args": {},
        "account": payload_faces.account_face(body, arguments),
    }
    if isinstance(body.get("results"), list):
        payload["phase"] = "outcome"
        payload["lines"] = [_result_line(r, _acting_platform(body)) for r in body["results"] if isinstance(r, dict)]
        for key in ("sent", "queued", "failed"):
            payload[key] = _int(body.get(key)) or 0
        if _int(body.get("spacing_seconds")) is not None:
            payload["spacing_seconds"] = body["spacing_seconds"]
        if body.get("replayed") is True:
            payload["replayed"] = True
        return payload
    items = body.get("items") if isinstance(body.get("items"), list) else []
    payload["phase"] = "plan"
    payload["lines"] = [_plan_line(i, _acting_platform(body)) for i in items if isinstance(i, dict)]
    payload["will_send"] = _int(body.get("will_send")) or 0
    payload["refused"] = _int(body.get("refused")) or 0
    cost = body.get("cost") if isinstance(body.get("cost"), dict) else {}
    if _int(cost.get("deliveries")) is not None:
        payload["deliveries"] = cost["deliveries"]
    # The batch price beside its deliveries: the user's yes is to a
    # priced batch, so the card shows the total the token binds.
    total = _num(cost.get("credits_total"))
    if total is not None and 0 <= total <= CREDITS_CAP:
        payload["credits_total"] = int(total) if total == int(total) else total
    if _int(body.get("spacing_seconds")) is not None:
        payload["spacing_seconds"] = body["spacing_seconds"]
    if _int(body.get("expires_in")) is not None:
        payload["expires_in"] = body["expires_in"]
    payload["approval_required"] = body.get("approval_required") is True
    status = _str(body.get("approval_status"), 20)
    if status:
        payload["approval_status"] = status
    approve = _approve_link(body.get("approval_url")) if payload["approval_required"] else None
    reconnect = any((line.get("error") or {}).get("reconnect") for line in payload["lines"])
    page_links = _compact({"approve": approve, "reconnect": links.accounts_url() if reconnect else None})
    if page_links:
        payload["links"] = page_links
    return payload


#: tool name → payload builder (assembled into ``payloads.BUILDERS``).
BUILDERS: dict[str, Callable[[str, dict, Optional[dict]], dict]] = {
    "list_received_replies": received_payload,
    "get_replies_to_answer": received_payload,
    "list_replies": my_replies_payload,
    "search_replies": my_replies_payload,
    "search_replies_by_parent": my_replies_payload,
    "answer_replies": answers_payload,
}


__all__ = [
    "ANSWER_LINE_KEYS",
    "BUILDERS",
    "MY_REPLY_ITEM_KEYS",
    "RECEIVED_ITEM_KEYS",
    "RESULT_LINE_KEYS",
    "answers_payload",
    "my_replies_payload",
    "received_payload",
]
