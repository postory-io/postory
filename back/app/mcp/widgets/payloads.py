"""What a card draws — an ALLOWLIST built from the tool's own dict.

The payload rides the result's ``_meta["postory.io/widget"]``, which neither
Claude nor ChatGPT feeds to the model; ``content`` keeps the full JSON the
model reads. So nothing here trims what the model sees — it only decides what
the iframe gets, and the rule is the opposite of the model's: **only what the
card draws**, key by key. A new field on a tool result reaches no widget until
it is named here.

Hard rules (``tests/unit/mcp/test_widget_payloads.py``):

* never a token or a key that authorises something — ``FORBIDDEN_KEYS``. A card
  runs third-party text next to a bridge that can call tools; it must hold
  nothing a call could spend. The first exception is the upload card's
  ``upload.token`` (``payloads_media_upload``): it can only put files on, list
  and remove files of one draft part for an hour, through ``/api/mcp/uploads``,
  and that card draws no third-party text. The generation card's ``start.token``
  (``payloads_generation._start``) is spent by one press of the button that names
  its price, and only on what that price was for; the voice card's (``payloads_voice``) the same way;
* a link is kept only when it points where it claims: ``permalink`` on X's,
  Threads' or Bluesky's own hosts, ``thumbnail`` on an origin the CSP allows, a Postory page link ours
  (``links.*``, composed from a UUID-validated id — a tool's ``report_url`` /
  ``web_url`` string is never passed through). Anything else is dropped;
* ``args`` are the call's own filters, allowlisted per tool, so a card's "Load
  more" and sort chips re-call the SAME read with the SAME scope.

A builder sees a successful result only — the middleware never calls one on an
error (``result_middleware``).

Layout (split 2026-09-25): shared constants and helpers in ``payload_common``,
the account faces in ``payload_faces``; the posts builder here; the calendar in
``payloads_calendar``; the reply cards in ``payloads_replies``; the post cards
in ``payloads_post_cards`` (rows from ``post_card_facts``); the media card in
``payloads_media``; an AI image or video in ``payloads_generation``; the upload card in ``payloads_media_upload``; the
characters and places in ``payloads_elements``; a new voice in ``payloads_voice``; the performance card in ``payloads_performance``. ``BUILDERS`` and
``build_payload`` stay here, so every card goes through the one forbidden-key
refusal below.
"""

from __future__ import annotations

from typing import Callable, Optional


# The shared constants and helpers live in ``payload_common`` (split
# 2026-09-25); re-imported here so ``payloads.X`` keeps meaning what it meant.
from app.mcp.widgets.payload_common import (  # noqa: F401  (re-exports)
    ARG_KEYS,
    ARG_MAX_LEN,
    FORBIDDEN_KEYS,
    PAYLOAD_VERSION,
    POST_HOSTS,
    X_HOSTS,
    _account,
    _acting_platform,
    _args,
    _freshness,
    _import_needed,
    _importing,
    _str,
    _selection,
    _thumbnail,
    _link_platform,
    _media_source_link,
    _post_link,
    _x_link,
    find_forbidden,
    stamp_clock,
)
from app.mcp import networks
from app.mcp.widgets import payload_faces
from app.mcp.widgets.pages import stamp_page
from app.mcp.widgets.payloads_media import BUILDERS as _MEDIA_BUILDERS, MEDIA_KEYS  # noqa: F401
from app.mcp.widgets.payloads_media_upload import BUILDERS as _UPLOAD_BUILDERS
from app.mcp.widgets.payloads_elements import BUILDERS as _ELEMENT_BUILDERS
from app.mcp.widgets.payloads_calendar import calendar_payload
from app.mcp.widgets.payloads_performance import BUILDERS as _PERFORMANCE_BUILDERS
from app.mcp.widgets.payloads_replies import BUILDERS as _REPLY_BUILDERS
from app.mcp.widgets.payloads_generation import BUILDERS as _GENERATION_BUILDERS
from app.mcp.widgets.payloads_post_cards import BUILDERS as _POST_CARD_BUILDERS
from app.mcp.widgets.payloads_voice import BUILDERS as _VOICE_BUILDERS

#: Numbers a post row shows.
_METRICS = ("views", "likes", "replies", "reposts", "quotes")

#: The allowlists themselves — the report and the tests read these.
POST_ITEM_KEYS = (
    "id", "created_at", "text", "permalink", "media_type", "thumbnail",
    *_METRICS, "metrics_as_of", "metrics_available", "similarity", "handle",
    "provisional", "is_quote_post", "platform", "text_truncated", "name", "avatar_url",
)


def _post_item(item: dict) -> dict:
    row: dict = {
        "id": _str(item.get("id"), 100),
        "created_at": _str(item.get("timestamp")),
        "text": item.get("text") if isinstance(item.get("text"), str) else "",
        "permalink": _post_link(item.get("permalink")),
        "media_type": _str(item.get("media_type"), 20) or "TEXT",
        "thumbnail": _thumbnail(item),
    }
    # The archive holds Threads and Bluesky posts too, so the
    # card's "View on …" names the host the link lands on; a hit of a search
    # over every account names its own network when it has no link.
    known = networks.provider(item.get("platform"))
    row["platform"] = _link_platform(row["permalink"]) or (known.platform if known else None)
    for key in _METRICS:
        value = item.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            row[key] = value
    for key in ("metrics_as_of", "handle"):
        if _str(item.get(key)):
            row[key] = _str(item.get(key))
    if item.get("metrics_available") is False:
        row["metrics_available"] = False
    for key in ("provisional", "is_quote_post", "text_truncated"):
        if item.get(key) is True:
            row[key] = True
    similarity = item.get("similarity")
    if isinstance(similarity, (int, float)) and not isinstance(similarity, bool):
        row["similarity"] = round(float(similarity), 3)
    # A row of a read over every account: its own account's face.
    row.update(payload_faces.row_face(item))
    return {k: v for k, v in row.items() if v is not None}


def posts_payload(tool: str, body: dict, arguments: Optional[dict]) -> dict:
    """``list_posts`` / ``search_posts`` → the posts card (§4 row 1)."""
    items = body.get("items") if isinstance(body.get("items"), list) else []
    args = _args(tool, arguments)
    payload: dict = {
        "v": PAYLOAD_VERSION,
        "widget": "posts",
        "tool": tool,
        "args": args,
        # The account's face (network, handle, name, avatar): payload_faces.
        "account": payload_faces.account_face(body, arguments),
        "items": [_post_item(i) for i in items if isinstance(i, dict)],
        "has_more": bool(body.get("has_more")),
        "freshness": _freshness(body),
        "import_needed": _import_needed(body),
        "importing": _importing(body),
    }
    selected = _selection(body)
    if selected:
        payload["selection"] = selected
    if tool == "list_posts":
        payload["sort"] = args.get("sort") or "recent"
    acting = body.get("acting_as")
    # A network whose posts carry no view count (its registry entry: Bluesky).
    if (isinstance(acting, dict) and not networks.has_views(_acting_platform(body))) or any(
        isinstance(i, dict) and i.get("views_available") is False for i in items
    ):
        payload["views_available"] = False
    if isinstance(body.get("next_cursor"), str):
        payload["next_cursor"] = body["next_cursor"]
    if isinstance(body.get("total"), int):
        payload["total"] = body["total"]
    if body.get("limit_reached") is True:
        payload["limit_reached"] = True
    if isinstance(body.get("unranked_without_metrics"), int):
        payload["unranked"] = body["unranked_without_metrics"]
    return payload


#: tool name → payload builder: the posts card here, the others from their own modules.
BUILDERS: dict[str, Callable[[str, dict, Optional[dict]], dict]] = {
    "list_posts": posts_payload,
    "search_posts": posts_payload,
    "list_scheduled": calendar_payload,
    **_REPLY_BUILDERS,
    **_MEDIA_BUILDERS,
    **_ELEMENT_BUILDERS,
    **_UPLOAD_BUILDERS,
    **_PERFORMANCE_BUILDERS,
    **_VOICE_BUILDERS,
}


#: tool → a builder that reads the CALLER's own rows (``payloads_post_cards``:
#: a write's answer is lean, a schedule's names ids only). It takes the
#: caller's ``user_id`` too and runs off the event loop (``result_middleware``).
#: The generation card's too (``payloads_generation``: the prompt, the start, the files).
CALLER_BUILDERS: dict[str, Callable[..., Optional[dict]]] = {**_POST_CARD_BUILDERS, **_GENERATION_BUILDERS}


def build_payload(
    tool: str, body: dict, arguments: Optional[dict], user_id=None
) -> Optional[dict]:
    """The card payload for ``tool``, or None when it has no card. A payload
    that would carry a forbidden key is refused whole (defence in depth: the
    builders above never copy one). A ``CALLER_BUILDERS`` card is built only
    for a known caller (``user_id``)."""
    if not isinstance(body, dict):
        return None
    if tool in CALLER_BUILDERS:
        payload = CALLER_BUILDERS[tool](tool, body, arguments, user_id) if user_id else None
    else:
        builder = BUILDERS.get(tool)
        payload = builder(tool, body, arguments) if builder is not None else None
    if payload is None or find_forbidden(payload):
        return None
    # One clock on every card, the user's, and the page it opens (``pages``).
    return stamp_page(stamp_clock(payload, user_id), body, arguments)


__all__ = [
    "ARG_KEYS",
    "ARG_MAX_LEN",
    "BUILDERS",
    "CALLER_BUILDERS",
    "FORBIDDEN_KEYS",
    "PAYLOAD_VERSION",
    "POST_ITEM_KEYS",
    "MEDIA_KEYS",
    "POST_HOSTS",
    "X_HOSTS",
    "build_payload",
    "calendar_payload",
    "find_forbidden",
    "posts_payload",
]
