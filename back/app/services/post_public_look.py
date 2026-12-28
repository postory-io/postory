"""How one account's post looks on its network, as anyone may read it.

The public pages (``/p/``, ``/r/``, ``/share/``) draw a post with the network's
own card, which needs more than its text and media: a video's title and cover, a
toot's warning, a Story's frame. This is the allow-list of what they get. Every
key is named here per network and kind of post, so a new setting stays private
until someone adds it. Never an id (a board's, a channel's, the cover file's),
who may reply, tags, or a whole link where the card prints its site alone.

A board has no name here: a draft keeps its id only, and Pinterest tells its
name to the account's own token.
"""

from __future__ import annotations

from typing import Any, Optional
from urllib.parse import urlsplit

from sqlalchemy.orm import Session

#: Per network, the settings its post shows to its readers.
_SHOWN: dict[str, tuple[str, ...]] = {
    "mastodon": ("visibility", "spoiler_text"),
    "pinterest": ("title",),
    "snapchat": ("title",),
    "youtube": ("title", "privacy_status", "has_paid_product_placement"),
}
#: A Business Profile post's, by its kind: another kind's leftovers never go out.
_GOOGLE_BUSINESS: dict[str, tuple[str, ...]] = {
    "update": ("call_to_action",),
    "event": ("call_to_action", "event_title", "event_start", "event_end"),
    "offer": ("event_title", "event_start", "event_end", "offer_coupon_code", "offer_terms"),
}


def sent_settings(plan) -> dict[str, Any]:
    """The network settings a plan's send applies: part 1's (the publisher's own rule), none meaning the defaults."""
    return dict(getattr(plan[0], "network_settings", None) or {}) if plan else {}


def _post_type(provider, plan, media: dict) -> Optional[dict[str, Any]]:
    """The kind of post the plan goes out as, with what decides its drawing."""
    ids = [str(mid) for mid in (plan[0][1] or [])] if plan else []
    first = next((media[mid].media_type for mid in ids if mid in media), None)
    chosen = provider.effective_post_type(sent_settings(plan).get("post_type"), len(ids), first)
    found = next((kind for kind in provider.post_types() if kind.id == chosen), None)
    if found is None:
        return None
    return {
        "kind": found.id,
        "label": found.label,
        "caption": found.caption,
        "comments": found.comments,
        "frame": found.frame,
        "image_aspect": list(found.image_aspect) if found.image_aspect else None,
    }


def _site(link: Any) -> Optional[str]:
    try:
        host = urlsplit(link).hostname if isinstance(link, str) else None
    except ValueError:
        return None
    return host.removeprefix("www.") if host else None


def _settings(platform: str, kind: Optional[str], sent: dict[str, Any]) -> Optional[dict[str, Any]]:
    if platform == "google_business":
        names, link = _GOOGLE_BUSINESS.get(kind or "", ()), sent.get("offer_redeem_url") if kind == "offer" else None
    else:
        names, link = _SHOWN.get(platform, ()), sent.get("link")
    shown = {name: sent[name] for name in names if sent.get(name) is not None}
    if site := _site(link):
        shown["link_domain"] = site
    return shown or None


def cover_file(db: Session, conn, plan) -> Any:
    """The library file the account's video goes out with as its cover: its owner's, live and usable; else None."""
    from app.services.networks.cover_file import COVER_KEY, cover_asset, cover_problem

    wanted = sent_settings(plan).get(COVER_KEY)
    asset = cover_asset(db, conn.user_id, wanted) if wanted else None
    return asset if asset is not None and cover_problem(asset, conn.platform) is None else None


def of(db: Session, conn, plan, media: dict) -> dict[str, Any]:
    """``{handle_prefix, post_type, settings, cover_url}`` of one account's delivery.
    ``media``: the plan's files by id (``post_share_links.media_rows``)."""
    from app.services.networks.registry import PROVIDERS
    from app.services.publish_failure_alert import handle_prefix_of

    platform = conn.platform if conn is not None else None
    provider = PROVIDERS.get(platform or "")
    look: dict[str, Any] = {"handle_prefix": handle_prefix_of(platform), "post_type": None, "settings": None,
                            "cover_url": None}
    if provider is None:
        return look
    look["post_type"] = _post_type(provider, plan, media)
    look["settings"] = _settings(platform, (look["post_type"] or {}).get("kind"), sent_settings(plan))
    cover = cover_file(db, conn, plan)
    look["cover_url"] = cover.public_url if cover is not None else None
    return look


__all__ = ["cover_file", "of", "sent_settings"]
