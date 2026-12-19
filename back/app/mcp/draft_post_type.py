"""``post_type`` on the draft tools: the kind of post an
account's network sends (a reel, a story, a carousel…), per account.

The value lives where the web composer keeps it,
``Post.per_connection_settings[<account>]["post_type"]`` (the network's
settings model validates it; delivery reads it through
``catalog.delivery_post_type``). One rule, the ``community_id`` one: the value
goes to every account of the draft whose network offers that kind
(``networks.post_types``: the provider's own ``post_types`` ids), the others
are skipped; refused only when no account of the draft offers it. ``""`` on an
edit clears it on every account with a choice, back to what its media make it.
The primary account takes it too (its entry in ``connection_platform_settings``),
unlike the X and Threads fields the primary keeps on top-level columns.
"""

from __future__ import annotations

from typing import Optional

from app.mcp import networks
from app.mcp.errors import McpFailure


def _choosers(targets) -> list:
    """The draft's accounts whose network has a ``post_type`` choice."""
    return [c for c in targets if networks.post_types(getattr(c, "platform", None))]


def check(targets, value: Optional[str]) -> None:
    """Refuse a ``post_type`` no account of the draft offers (``invalid_argument``,
    ``capability: post_type``), naming the networks that offer it and the kinds
    this draft's accounts have. None (not sent) and ``""`` (clear) pass."""
    if not value:
        return
    if any(value in networks.post_types(c.platform) for c in targets):
        return
    from app.mcp.default_account import label_for

    offering = networks.post_type_platforms(value)
    choosers = _choosers(targets)
    lead = (
        f"post_type {value} is a kind of post on {networks.names(offering)} only, and no account "
        "of this draft offers it"
        if offering
        else f"post_type {value} is not a kind of post on any network you post to"
    )
    mine = "; ".join(
        f"{label_for(c.platform, c.platform_username)}: {', '.join(networks.post_types(c.platform))}"
        for c in choosers
    )
    raise McpFailure(
        lead + (f" (this draft's kinds: {mine})." if mine else "."),
        code="invalid_argument",
        capability="post_type",
        networks=list(offering),
        accounts=[
            {"connection_id": str(c.id), "platform": c.platform,
             "post_types": list(networks.post_types(c.platform))}
            for c in choosers
        ],
        hint="Pick one of the kinds the draft's accounts offer, or add an account whose network offers it.",
    )


def settings(targets, value: Optional[str]) -> dict:
    """``{connection id: {"post_type": …}}`` for the accounts it applies to:
    the value on each account whose network offers it, ``None`` (clear) on each
    with a choice for ``""``; ``{}`` when not sent."""
    if value is None:
        return {}
    check(targets, value)
    if value == "":
        return {c.id: {"post_type": None} for c in _choosers(targets)}
    return {c.id: {"post_type": value} for c in targets if value in networks.post_types(c.platform)}


def merge(base: dict, targets, value: Optional[str]) -> dict:
    """``base`` (``connection_platform_settings``: id → input) with the
    ``post_type`` of each account it applies to set on its entry."""
    from app.schemas.post import ConnectionPlatformSettingsInput

    out = dict(base)
    for cid, values in settings(targets, value).items():
        known = out[cid].model_dump(exclude_unset=True) if cid in out else {}
        out[cid] = ConnectionPlatformSettingsInput(**{**known, **values})
    return out


def effective(post, connection) -> Optional[str]:
    """The kind of post ``connection`` gets from ``post``: its stored choice,
    else what part 1's media make it (``delivery_post_type``); None where its
    network has one kind."""
    if connection is None or not networks.post_types(connection.platform):
        return None
    from app.services.networks.catalog import delivery_post_type

    return delivery_post_type(connection.platform, None, post, connection.id)


def chosen(post, connection) -> bool:
    """Whether the account's kind is the user's (stored) rather than its media's."""
    entry = (post.per_connection_settings or {}).get(str(connection.id)) or {}
    return entry.get("post_type") is not None
