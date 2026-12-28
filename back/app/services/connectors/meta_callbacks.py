"""What Meta's deauthorize and data-deletion callbacks do to our rows.

Both arrive verified (``meta_signed_request``) with the product that signed them
and the app-scoped ``user_id`` of the person who removed the app. That id is the
``platform_user_id`` we stored at connect (Threads), or, for a Page or an
Instagram account, ``platform_auth_meta.meta_user_id`` (``meta_connect``) — for
every Postory user who connected that account.

A callback reaches only the rows its app authorized. Instagram has three ways in
(``instagram_graph.auth_variant``): the Instagram-Login app's user id
is the Instagram account id itself, the same id an "Instagram (via Facebook)"
row stores, so without the way in, removing one app would revoke or delete the
rows the other still serves. Instagram Login ("instagram") → its own
``instagram_login`` rows; the Meta app ("meta") → Pages and the
``facebook_login`` and ``unified_login`` Instagram rows.

- Deauthorize: the grant is gone, so the rows are marked ``revoked`` — the same
  dead-token state a failed Threads refresh writes. The connection-auth alert
  pass then tells each owner to reconnect; nothing is deleted.
- Data deletion: each row goes through ``disconnect_connection``, the path a
  user's own Disconnect takes (its imported posts, runs and deliveries with it),
  and Meta gets a confirmation code and a status URL. The code is an HMAC of the
  request sealed with the server's secret, so the status page can tell a code we
  answered from an invented one with no table.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from datetime import datetime, timedelta, timezone

from fastapi import BackgroundTasks
from sqlalchemy.orm import Session

from app.config import settings
from app.models.social_connection import SocialConnection
from app.services.connectors.instagram_graph import auth_variant
from app.services.connectors.lifecycle import disconnect_connection
from app.services.connectors.meta_oauth import FACEBOOK_LOGIN, INSTAGRAM_LOGIN, UNIFIED_LOGIN
from app.services.connectors.meta_signed_request import META_CONNECT_NETWORKS, PRODUCT_PLATFORMS

logger = logging.getLogger(__name__)


#: Networks whose row keeps the signer's id beside its own (``meta_connect``):
#: a Page or Instagram account id is the row's ``platform_user_id``, while
#: Meta's callback names the person — ``platform_auth_meta.meta_user_id``.
_SIGNER_IN_AUTH_META = META_CONNECT_NETWORKS


def _signer_id(row: SocialConnection) -> str | None:
    try:
        meta = json.loads(row.platform_auth_meta or "{}")
    except (TypeError, ValueError):
        return None
    value = meta.get("meta_user_id") if isinstance(meta, dict) else None
    return str(value) if value else None


#: Product → the ways into Instagram its app grants (the rows it may touch).
_INSTAGRAM_VARIANTS: dict[str, tuple[str, ...]] = {
    "instagram": (INSTAGRAM_LOGIN,), "meta": (FACEBOOK_LOGIN, UNIFIED_LOGIN),
}


def _authorized_by(product: str, row: SocialConnection) -> bool:
    """Whether ``product``'s app is the one that granted ``row``."""
    if row.platform != "instagram":
        return True
    return auth_variant(row) in _INSTAGRAM_VARIANTS.get(product, ())


def _rows_for(db: Session, product: str, platform_user_id: str):
    platforms = PRODUCT_PLATFORMS[product]
    rows = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.platform.in_(platforms),
            SocialConnection.platform_user_id == platform_user_id,
        )
        .all()
    )
    held = {row.id for row in rows}
    # platform_auth_meta is encrypted: read in Python, over these networks only.
    scanned = [p for p in platforms if p in _SIGNER_IN_AUTH_META]
    if scanned:
        rows += [
            row
            for row in db.query(SocialConnection)
            .filter(SocialConnection.platform.in_(scanned), SocialConnection.platform_auth_meta.isnot(None))
            .all()
            if row.id not in held and _signer_id(row) == str(platform_user_id)
        ]
    return [row for row in rows if _authorized_by(product, row)]


#: Meta's clock and ours may differ by this much.
_CLOCK_SLACK = timedelta(seconds=60)


def _later(moment: datetime | None, issued_at: int | None) -> bool:
    """Whether ``moment`` is after the callback was issued: what it revokes is an earlier grant or row, so a request
    sent again later (Meta's retry, or a copy of it) never touches an account connected since. False with either
    unknown: the callback then acts. No age limit on the request itself: a late deletion request is still owed."""
    if moment is None or not issued_at:
        return False
    return moment > datetime.fromtimestamp(issued_at, timezone.utc) + _CLOCK_SLACK


def deauthorize_meta_account(db: Session, product: str, platform_user_id: str, issued_at: int | None = None) -> int:
    """Mark that account's rows revoked, but one granted again since ``issued_at``; returns how many."""
    rows = [row for row in _rows_for(db, product, platform_user_id)
            if not _later(row.token_refreshed_at or row.created_at, issued_at)]
    for row in rows:
        row.token_status = "revoked"
    db.commit()
    logger.info("Meta deauthorize (%s): %d connection(s) marked revoked", product, len(rows))
    return len(rows)


def _status_seal(request_id: str) -> str:
    """Six hex characters only Postory can make for ``request_id`` (the server's
    own secret): what lets the status page tell a code we answered from an
    invented one with no table."""
    message = f"data-deletion-status:{request_id}".encode()
    return hmac.new(settings.jwt_secret_key.encode(), message, hashlib.sha256).hexdigest()[:6].upper()


def meta_deletion_code(secret: str, product: str, platform_user_id: str, issued_at: int | None) -> str:
    """A short code for one deletion request, the same every time it is asked:
    the request's id (12 hex) and its seal (6 hex, ``_status_seal``)."""
    message = f"data-deletion:{product}:{platform_user_id}:{issued_at or 0}".encode()
    request_id = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()[:12].upper()
    return f"{request_id}{_status_seal(request_id)}"


def meta_deletion_status(code: str | None) -> str:
    """``processed`` for a code this server answered a deletion request with (it
    is minted only once the rows are deleted), else ``unknown`` — an invented,
    mistyped or pre-seal code (S7-T2: the page said "processed"
    for any code)."""
    value = (code or "").strip().upper()
    if len(value) != 18 or any(ch not in "0123456789ABCDEF" for ch in value):
        return "unknown"
    return "processed" if hmac.compare_digest(value[12:], _status_seal(value[:12])) else "unknown"


def meta_deletion_status_url(code: str) -> str:
    return f"{settings.frontend_url.rstrip('/')}/data-deletion?code={code}"


async def delete_meta_account_data(
    db: Session,
    product: str,
    platform_user_id: str,
    background_tasks: BackgroundTasks,
    issued_at: int | None = None,
) -> int:
    """Disconnect every row of that account, as its owner's Disconnect would, but one made since ``issued_at``;
    returns how many."""
    targets = [(row.user_id, row.id) for row in _rows_for(db, product, platform_user_id)
               if not _later(row.created_at, issued_at)]
    for owner_id, connection_id in targets:
        await disconnect_connection(db, owner_id, connection_id, background_tasks)
    logger.info("Meta data deletion (%s): %d connection(s) deleted", product, len(targets))
    return len(targets)
