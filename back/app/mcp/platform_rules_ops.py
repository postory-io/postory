"""``get_platform_rules``' body: one network's posting rules, from its provider.

Every number comes from the network registry (``services/networks``)
or the code that enforces it beside it — the counter (``post_length``), the
part cap (``post_delivery_validation.MAX_PARTS``) and the upload types
(``media_types``) — so this answer cannot drift from what ``preflight_publish``
refuses. With a ``connection_id`` the text limit and the capabilities are that
account's (X Premium, a Threads account without the reply permission), and a
settings field whose choices are the account's own (``x-postory-options``) has
them read live in ``account_choices`` (``account_choices_ops``).
"""

from __future__ import annotations

from dataclasses import asdict, fields
from typing import Any, Optional
from uuid import UUID

from app.mcp.accounts import _one_account, publish_platforms, require_network_open
from app.mcp.default_account import account_ref
from app.mcp.errors import McpFailure
from app.services.networks.base import Capabilities, NetworkProvider
from app.services.networks.registry import get_provider


def _text(p: NetworkProvider, account: Any) -> dict:
    from app.services.networks.catalog import text_tier
    from app.services.post_length import counting_note

    out: dict = {
        "counting": p.text.counting,
        "unit": "graphemes" if p.text.counting == "graphemes" else "characters",
        "counting_note": counting_note(p.platform),
        # What to write within: the base limit unless the account is known paid.
        "limit": p.text.advise_limit(account),
    }
    if p.text.premium_limit is not None:
        out["tiers"] = {"free": p.text.limit, "premium": p.text.premium_limit}
        if account is not None:
            out["tier"] = text_tier(p, account)
            # What a publish is refused past: the base limit only for an account
            # the network told us is free.
            out["publish_limit"] = p.text.publish_limit(account)
    return out


def _links(p: NetworkProvider) -> dict:
    # X: `post_delivery_validation` refuses a link in the first part
    # (`link_in_first_part`); no other network has that rule.
    return {"max_per_part": p.text.max_links, "allowed_in_first_part": p.link_in_first_part}


def _media(p: NetworkProvider, account_limit: int) -> dict:
    from app.services.media_types import ALLOWED_AUDIO_TYPES, ALLOWED_IMAGE_TYPES, ALLOWED_VIDEO_TYPES
    from app.services.networks.registry import attachment_limits

    m = attachment_limits(p, account_limit)
    formats = m.pop("image_mimes")
    m["image_types"] = sorted(ALLOWED_IMAGE_TYPES) if formats is None else formats
    m["video_types"] = sorted(ALLOWED_VIDEO_TYPES)
    # Audio: a part's count (0: the network takes none, alone), its types and size.
    audio = m.pop("audio_mimes")
    m["audio_types"] = (sorted(ALLOWED_AUDIO_TYPES) if audio is None else audio) if m["max_audios"] else []
    return m


def _raw_schema(p: NetworkProvider) -> Optional[dict]:
    schema = getattr(p, "settings_schema", None)
    return schema() if callable(schema) else schema


def _settings_schema(schema: Optional[dict]) -> Optional[dict]:
    """The provider's per-account settings JSON Schema as apps see it
    (``account_choices_ops.schema_for_apps``), or None until it has one."""
    from app.mcp.account_choices_ops import schema_for_apps

    return schema_for_apps(schema) or None


def _creator_choices(p: NetworkProvider, schema: Optional[dict]) -> Optional[dict]:
    """The settings the account's owner picks on Postory's review screen for each
    delivery (``x-postory-creator-preview``), left out of ``settings_schema``: their
    names and where they are picked; None for a network with none."""
    from app.services.networks.settings_models import CREATOR_PREVIEW

    props = (schema or {}).get("properties")
    keys = [k for k, v in props.items() if isinstance(v, dict) and v.get(CREATOR_PREVIEW)] if isinstance(props, dict) else []
    if not keys:
        return None
    return {
        "fields": keys,
        "note": (
            f"Not in settings_schema and not settable through network_settings: {', '.join(keys)}. "
            f"The account's owner picks them on Postory's {p.label} review screen for each delivery; "
            "the draft's page does not show them. That screen's link (preview_url) comes in the "
            "schedule_draft, publish_draft or preflight_publish answer."
        ),
        "hint_id": "creator_choices",
    }


def rules(platform: str, account: Any = None) -> dict:
    """The answer for ``platform`` (one of ``publish_platforms``), for ``account`` when given."""
    from app.services.post_delivery_validation import MAX_PARTS

    p = get_provider(platform)
    media_limit = p.media_item_limit(account)
    capabilities = {f.name: p.capability_state(account, f.name) for f in fields(Capabilities)}
    schema = _raw_schema(p)
    out: dict = {
        "platform": p.platform,
        "label": p.label,
        "text": _text(p, account),
        "thread": {
            "state": capabilities["thread"],
            # A network with no threads (LinkedIn) takes one part.
            "max_parts": MAX_PARTS if p.thread_mode != "none" else 1,
            "part_limit": p.text.advise_limit(account),
        },
        "links": _links(p),
        "media": _media(p, media_limit),
        "post_types": [asdict(kind) for kind in p.post_types_for_limit(media_limit)],
        "capabilities": capabilities,
        "settings_schema": _settings_schema(schema),
    }
    creator = _creator_choices(p, schema)
    if creator is not None:
        out["creator_choices"] = creator
    if account is not None:
        out["account"] = account_ref(account)
    return out


def _platform(value: Optional[str]) -> str:
    platform = (value or "").strip().lower()
    known = list(publish_platforms())
    if platform not in known:
        require_network_open(platform)
        raise McpFailure(
            "platform must be one of the networks Postory publishes to.",
            code="invalid_argument",
            platforms=known,
        )
    return platform


def run(caller, platform: Optional[str], connection_id: Optional[UUID]) -> dict:
    """Worker thread: resolve the platform, the named account (if any), answer."""
    from app.mcp import account_choices_ops

    name = _platform(platform)
    if connection_id is None:
        return {**rules(name), **(account_choices_ops.unlisted(name) or {})}
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        account = _one_account(db, caller, connection_id, platforms=publish_platforms())
        if account.platform != name:
            raise McpFailure(
                "connection_id is an account on another platform.",
                code="invalid_argument",
                account_platform=account.platform,
            )
        out = rules(name, account)
        # The account's own choices of a field marked `x-postory-options`, read live.
        choices = account_choices_ops.read(db, caller, account)
        if choices is not None:
            out["account_choices"] = choices
        return out
    finally:
        db.close()


def list_networks(caller) -> dict:
    """``list_networks``' body: every network a post may target now, in the
    registry's order, each with what an automation needs to offer it (its
    post kinds, text limit, threads and capabilities). A preview network only
    for whom it is open (``publish_platforms``). Reads the registry only."""
    from dataclasses import asdict

    out = []
    for name in publish_platforms():
        p = get_provider(name)
        media_limit = p.media_item_limit(None)
        capabilities = {f.name: p.capability_state(None, f.name) for f in fields(Capabilities)}
        out.append({
            "network": p.platform,
            "label": p.label,
            "text_limit": p.text.advise_limit(None),
            "thread": capabilities["thread"] != "unsupported",
            "post_types": [asdict(kind) for kind in p.post_types_for_limit(media_limit)],
            "capabilities": capabilities,
        })
    return {"networks": out}
