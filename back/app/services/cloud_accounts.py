"""Social accounts connected on Postory Cloud and shown in a linked copy.

Such a row has the account's name and picture but no token: the cloud holds it and sends from it, so
its deliveries are handed over (``services/cloud_link``) and nothing here may call the network for it.
Postory Cloud itself has none.
"""

import time
from typing import Any, Optional

from sqlalchemy import exists, or_

from app.config import settings
from app.models.social_connection import SocialConnection
from app.services.coded_http_error import CodedHTTPException

#: ``social_connections.auth_version`` of an account the cloud holds.
CLOUD_AUTH = "cloud"

ON_CLOUD = "account_on_postory_cloud"

_OFFERED_FOR_S = 3
_offered: dict[str, tuple[float, frozenset[str]]] = {}


def on_cloud(connection: Optional[object]) -> bool:
    return getattr(connection, "auth_version", None) == CLOUD_AUTH


def held_here():
    """SQL: the accounts whose tokens are here."""
    return or_(SocialConnection.auth_version.is_(None), SocialConnection.auth_version != CLOUD_AUTH)


def sent_by_cloud(connection_id):
    """SQL: a delivery row (its account column given) the cloud sends. False for a row with no account."""
    return exists().where(SocialConnection.id == connection_id, SocialConnection.auth_version == CLOUD_AUTH)


def reconnect_there(connection: object) -> CodedHTTPException:
    who = getattr(connection, "platform_username", None) or getattr(connection, "platform_display_name", None)
    name = f"@{who}" if getattr(connection, "platform_username", None) else who or "the account"
    return CodedHTTPException(
        409, f"Reconnect {name} on Postory Cloud before publishing", code=ON_CLOUD,
        fields={"platform": getattr(connection, "platform", None)},
    )


def refuse_on_cloud(connection: Optional[object]) -> None:
    """What only the side holding the account's token can do."""
    if on_cloud(connection):
        raise CodedHTTPException(
            409, "This account is connected on Postory Cloud. Change it there.", code=ON_CLOUD,
            fields={"platform": connection.platform},
        )


def offered(user: Any) -> frozenset[str]:
    """The networks whose accounts ``user`` (a ``User``, or anything with ``user_id``) can connect on the
    Postory Cloud account this copy is linked to. Asked for every network of a list, so kept a moment."""
    user_id = getattr(user, "user_id", None) or getattr(user, "id", None)
    if not settings.own_network_apps or user_id is None:
        return frozenset()
    key, now = str(user_id), time.monotonic()
    kept = _offered.get(key)
    if kept is None or now - kept[0] > _OFFERED_FOR_S:
        if len(_offered) > 1000:
            _offered.clear()
        kept = _offered[key] = (now, _read_offered(user_id))
    return kept[1]


def _read_offered(user_id) -> frozenset[str]:
    from app.database import SessionLocal
    from app.models.sync import CloudLink

    with SessionLocal() as db:
        state = db.query(CloudLink.state).filter(CloudLink.user_id == user_id).scalar()
    return frozenset(((state or {}).get("account") or {}).get("networks") or ())


def forget_offered(user_id) -> None:
    """The link changed: this process reads it again."""
    _offered.pop(str(user_id), None)


def channels_page() -> str:
    """Settings → Channels of Postory Cloud."""
    return f"{settings.postory_cloud_url.rstrip('/')}/settings/channels"


def manage_url(connection: object) -> Optional[str]:
    """Where an account the cloud holds is reconnected or disconnected; None for one held here."""
    if not on_cloud(connection):
        return None
    # Instagram has two ways in, and only the cloud knows which is this account's.
    if getattr(connection, "token_status", None) == "valid" or connection.platform == "instagram":
        return channels_page()
    return f"{channels_page()}?connect={connection.platform}&reconnect=1&account={connection.id}"


__all__ = [
    "CLOUD_AUTH", "ON_CLOUD", "channels_page", "forget_offered", "held_here", "manage_url", "offered", "on_cloud",
    "reconnect_there", "refuse_on_cloud", "sent_by_cloud",
]
