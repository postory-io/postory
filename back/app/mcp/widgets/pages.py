"""The Postory page each card opens (every card has a button to the place on our site where its thing is
opened, viewed or edited).

One place for all of them. :data:`HOME` is each card's own page, written into the card when it is built (``build.py`` →
``_bridge.js`` ``HOME``), so a card that is still loading, says an error or lost its payload on the way has the button
too; :func:`stamp_page` adds the exact page to a payload where the answer names one (that account, that draft), beside
the clock. ``_kit.js`` ``header`` draws the button; a card's own header action (a draft, an element) goes before it.

Links are ours (``links.*``), composed from UUID-checked ids only.
"""

from __future__ import annotations

from typing import Optional

from app.mcp import links
from app.mcp.widgets.payload_common import _uuid

#: What :func:`stamp_page` adds to any card's payload, beside its builder's own keys.
PAGE_KEYS = frozenset({"page"})

#: widget → its page: ``(label, url)``. A card with no row here has no button: the catalog test names it.
HOME = {
    "posts": ("Open channels", links.accounts_url),
    "performance": ("Open analytics", links.analytics_url),
    "my_replies": ("Open channels", links.accounts_url),
    "received_replies": ("Open channels", links.accounts_url),
    "reply_answers": ("Open channels", links.accounts_url),
    "calendar": ("Open calendar", links.calendar_url),
    "post_cards": ("Open calendar", links.calendar_url),
    "media": ("Open library", links.media_library_url),
    "media_upload": ("Open library", links.media_library_url),
    "generation": ("Open library", links.media_library_url),
    "voice": ("Open library", links.media_library_url),
    "elements": ("Open elements", links.elements_url),
}


def home(widget: str) -> Optional[dict]:
    """``{label, url}`` of a card's own page, or None."""
    found = HOME.get(widget)
    return {"label": found[0], "url": found[1]()} if found else None


def _exact(payload: dict, body: dict, arguments: Optional[dict]) -> Optional[tuple[str, str]]:
    from app.mcp.widgets import payload_faces as faces

    widget, args = payload.get("widget"), arguments if isinstance(arguments, dict) else {}
    if widget in ("posts", "performance", "my_replies", "received_replies", "reply_answers"):
        account = faces.account_id(body, args)
        if account is None:
            return None
        if widget == "performance":
            return "Open analytics", links.analytics_url(account)
        answers = widget in ("received_replies", "reply_answers")
        return ("Open replies" if answers else "Open posts"), links.account_data_url(account, replies=answers)
    if widget == "voice" and payload.get("mode") == "connect":
        return "Open connectors", links.connectors_url()
    if widget in ("post_cards", "media", "media_upload"):
        posts = payload.get("posts") if isinstance(payload.get("posts"), list) else []
        if len(posts) == 1 and isinstance(posts[0], dict) and posts[0].get("link"):
            return ("Open draft" if posts[0].get("state") == "draft" else "Open post"), posts[0]["link"]
        if payload.get("mode") == "published_list":
            return "Open published", links.published_url()
        post_id = _uuid(args.get("post_id")) if widget != "post_cards" else None
        if post_id and payload.get("mode") in (None, "post_image"):
            return "Open post" if widget == "media" else "Open draft", links.draft_url(post_id)
    return None


def stamp_page(payload: dict, body: dict, arguments: Optional[dict]) -> dict:
    """The exact page of this answer, where there is one closer than the card's own. Never raises: the card then opens
    its own page."""
    try:
        found = _exact(payload, body, arguments)
    except Exception:  # noqa: BLE001 — a link never costs the card
        found = None
    if found:
        payload["page"] = {"label": found[0], "url": found[1]}
    return payload


__all__ = ["HOME", "PAGE_KEYS", "home", "stamp_page"]
