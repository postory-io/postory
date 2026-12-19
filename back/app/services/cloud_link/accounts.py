"""The cloud account's social accounts, as rows of this copy (``services/cloud_accounts``).

A row keeps the id it has there, so a post names the same account on both sides. One account of a
network has one owner: where it is connected here with a token of its own, it is not mirrored.
"""

import asyncio
import logging
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.models.sync import CloudLink
from app.models.user import User
from app.services.cloud_accounts import CLOUD_AUTH, held_here
from app.services.social_account_ownership import social_account_ownership_exempt

logger = logging.getLogger(__name__)

NEEDS_RECONNECT = "needs_reconnect"
#: Why an account of the cloud has no row here.
CONNECTED_HERE = "connected_here"


def mirrors(db: Session, user_id) -> dict[UUID, SocialConnection]:
    rows = db.query(SocialConnection).filter(
        SocialConnection.user_id == user_id, SocialConnection.auth_version == CLOUD_AUTH)
    return {row.id: row for row in rows}


def own_ids(db: Session, user_id) -> set[str]:
    """The user's accounts connected here: the cloud never hears of them."""
    rows = db.query(SocialConnection.id).filter(SocialConnection.user_id == user_id, held_here())
    return {str(row_id) for (row_id,) in rows}


def _write(row: SocialConnection, seen: dict) -> None:
    row.platform_username, row.platform_display_name = seen["username"], seen["name"]
    row.platform_avatar_url, row.linkedin_public_id = seen["avatar"], seen["linkedin_public_id"]
    row.verified_type, row.subscription_type = seen["verified_type"], seen["subscription_type"]
    row.granted_scopes, row.reply_permission = seen["scopes"], seen["reply_permission"]
    row.tz, row.bio, row.followers_count = seen["tz"], seen["bio"], seen["followers"]
    row.token_status = "expired" if seen["problem"] == NEEDS_RECONNECT else "valid"


def sync(db: Session, user: User, link: CloudLink, listed: list[dict]) -> None:
    """Make the rows follow ``listed``. Commits."""
    here = mirrors(db, user.id)
    exempt = social_account_ownership_exempt(user)
    notes = {}
    for seen in listed:
        row = here.pop(UUID(seen["id"]), None)
        if row is None:
            own = db.query(SocialConnection.id).filter(
                (SocialConnection.id == UUID(seen["id"]))
                | ((SocialConnection.platform == seen["platform"])
                   & (SocialConnection.platform_user_id == seen["platform_user_id"])
                   & (SocialConnection.platform_user_id.isnot(None))),
            ).first()
            if own is not None:
                notes[seen["id"]] = {**_brief(seen), "problem": CONNECTED_HERE}
                continue
            row = SocialConnection(
                id=UUID(seen["id"]), user_id=user.id, platform=seen["platform"],
                platform_user_id=seen["platform_user_id"], ownership_exempt=exempt, auth_version=CLOUD_AUTH,
            )
            db.add(row)
        _write(row, seen)
        notes[seen["id"]] = _brief(seen)
    link.state = {**(link.state or {}), "accounts": notes}
    db.commit()
    for row in here.values():
        drop(db, user.id, row.id)


def _brief(seen: dict) -> dict:
    return {key: seen[key] for key in ("platform", "username", "name", "problem")}


def drop(db: Session, user_id, connection_id) -> None:
    """Take a mirrored account away: disconnected in the cloud, or the link ended. Its token is not here
    to revoke, and what waits in the cloud's queue is the cloud's."""
    from app.services.connectors.lifecycle import disconnect_connection

    asyncio.run(disconnect_connection(db, user_id, connection_id, None, revoke=False))


def unseen(db: Session, user_id, link: CloudLink) -> list[str]:
    """The cloud's accounts this copy has no row for: what a post says of them there stays."""
    here = {str(row_id) for row_id in mirrors(db, user_id)}
    return sorted(set((link.state or {}).get("accounts", {})) - here)


__all__ = ["CONNECTED_HERE", "drop", "mirrors", "own_ids", "sync", "unseen"]
