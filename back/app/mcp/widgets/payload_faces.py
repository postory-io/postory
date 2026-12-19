"""The account a card shows — its network, handle, name and avatar.

A read's answer names its account only by ``acting_as`` (``{"x": "handle"}``,
``identity.block``): no picture, no display name, and the model must not get
them (its content stays as it is). So the card's face of the account is looked
up here, beside the payload: ``_kit.js``'s account shape
``{platform, handle, name?, avatar_url?}``.

* ``platform`` and ``handle`` come from ``acting_as`` alone (no DB);
* ``name`` and ``avatar_url`` from that account's ``social_connections`` row:
  the caller's own (``resolve_caller().user_id``), found by the call's own
  ``connection_id`` when it is a UUID, else by platform and handle — one
  indexed read of at most two rows, nothing written. Two rows for one handle
  (a reconnect) take the call's id or nothing;
* ``avatar_url`` passes only where the card's CSP would load it and the browser
  reads it the same way (``_media_source_link``: https, no userinfo or port);
  a stale Threads or X picture fails to load and the kit draws initials.

The read runs where the card is built — the result middleware, on the event
loop — so a face is kept ``CACHE_SECONDS`` per (user, platform, handle), at
most ``CACHE_MAX`` of them: one short indexed read per account per few
minutes, never one per card.

Never fails the tool or the card: any error (no caller — a test, the harness's
fixtures — no row, a DB fault) leaves the face at platform and handle, and the
kit draws initials. ``connection_face`` is the one seam the dev harness
replaces (its fixtures carry no user).
"""

from __future__ import annotations

import logging
import time
from typing import Optional

from app.mcp import networks
from app.mcp.widgets.payload_common import _media_source_link, _str, _uuid

logger = logging.getLogger(__name__)

NAME_CAP = 100
CACHE_SECONDS = 300
CACHE_MAX = 512
#: (user_id, platform, handle, connection_id) → (expires_at, face).
_CACHE: dict[tuple, tuple[float, dict]] = {}


def acting(body: dict) -> tuple[Optional[str], Optional[str]]:
    """``(platform, handle)`` of the account this answer acted on, or Nones."""
    block = body.get("acting_as") if isinstance(body, dict) else None
    if not isinstance(block, dict):
        return None, None
    # acting_as names the account by its network (``identity.block``): one
    # the MCP surface publishes to.
    for platform in networks.publish_platforms():
        handle = _str(block.get(platform), 255)
        if handle:
            return platform, handle.lstrip("@")
    return None, None


def connection_face(platform: str, handle: str, connection_id: Optional[str]) -> dict:
    """``{name?, avatar_url?}`` from the caller's own connection row, or ``{}``."""
    return {k: v for k, v in _connection(platform, handle, connection_id).items() if k != "id"}


def account_id(body: dict, arguments: Optional[dict] = None) -> Optional[str]:
    """The connection id of the one account an answer is of: the call's own, else the caller's row of the network and
    handle it acted as. None for several accounts, or none."""
    if isinstance(body.get("accounts"), list) and len(body["accounts"]) > 1:
        return None
    asked = _uuid(arguments.get("connection_id")) if isinstance(arguments, dict) else None
    if asked:
        return asked
    platform, handle = acting(body)
    return _connection(platform, handle, None).get("id") if platform and handle else None


def _connection(platform: str, handle: str, connection_id: Optional[str]) -> dict:
    """``{id, name?, avatar_url?}`` of that row, kept :data:`CACHE_SECONDS`."""
    from sqlalchemy import func, select

    from app.database import SessionLocal
    from app.mcp.auth import resolve_caller
    from app.models.social_connection import SocialConnection as SC

    try:
        user_id = resolve_caller().user_id
    except Exception:  # noqa: BLE001 — no caller (a test, the harness): no face
        return {}
    key = (user_id, platform, handle.lower(), connection_id)
    hit = _CACHE.get(key)
    now = time.monotonic()
    if hit is not None and hit[0] > now:
        return dict(hit[1])
    query = select(SC.id, SC.platform_display_name, SC.platform_avatar_url).where(
        SC.user_id == user_id, SC.platform == platform,
        func.lower(SC.platform_username) == handle.lower(),
    ).limit(2)
    db = SessionLocal()
    try:
        rows = db.execute(query).all()
    finally:
        db.close()
    if len(rows) > 1:
        rows = [r for r in rows if connection_id and str(r.id) == connection_id]
    out: dict = {}
    if len(rows) == 1:
        out["id"] = str(rows[0].id)
        name = _str((rows[0].platform_display_name or "").strip(), NAME_CAP)
        if name:
            out["name"] = name
        avatar = _media_source_link(rows[0].platform_avatar_url)
        if avatar:
            out["avatar_url"] = avatar
    if len(_CACHE) >= CACHE_MAX:
        _CACHE.clear()
    _CACHE[key] = (now + CACHE_SECONDS, out)
    return dict(out)


def row_face(row: dict) -> dict:
    """``{name?, avatar_url?}`` of the account one row names — a row of a read
    over every account (``connection_id``, ``platform``,
    ``handle`` on the row), so each row shows its own picture, not initials.
    ``{}`` for a row that names no account; never fails the card."""
    if not isinstance(row, dict):
        return {}
    known = networks.provider(row.get("platform"))
    handle = _str(row.get("handle"), 255)
    connection_id = _uuid(row.get("connection_id"))
    if not (known and handle and connection_id):
        return {}
    try:
        return connection_face(known.platform, handle.lstrip("@"), connection_id)
    except Exception:  # noqa: BLE001 — a face never costs the card
        logger.warning("card row face failed", exc_info=True)
        return {}


def account_face(body: dict, arguments: Optional[dict] = None) -> dict:
    """``{handle, platform, name?, avatar_url?}`` — the card's ``account``;
    ``{}`` when the answer names no account."""
    platform, handle = acting(body)
    if not handle:
        account = body.get("account") if isinstance(body, dict) else None
        bare = _str(account.get("handle")) if isinstance(account, dict) else None
        return {"handle": bare} if bare else {}
    face: dict = {"handle": handle[:64], "platform": platform}
    connection_id = _uuid((arguments or {}).get("connection_id")) if isinstance(arguments, dict) else None
    try:
        face.update(connection_face(platform, handle, connection_id))
    except Exception:  # noqa: BLE001 — a face never costs the card
        logger.warning("card account face failed", exc_info=True)
    return face


__all__ = ["account_face", "account_id", "acting", "connection_face", "row_face"]
