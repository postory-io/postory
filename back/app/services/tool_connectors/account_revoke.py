"""The connector grants of an account being deleted, revoked at their servers.

Deleting the user cascades ``tool_connections`` away, which tells the server nothing:
Postory would stay an authorised app in the person's Notion or Trello. As for a social
connection (``services/connector_revoke``), each grant is copied before the delete and
revoked after its commit by a task (``tasks/tool_connector_revoke``). It travels sealed
with ``TOKEN_ENCRYPTION_KEY``, never as a plaintext token. Nothing here raises: a grant
that can't be read or queued never stops an account deletion.
"""

from __future__ import annotations

import json
import logging
import uuid

from sqlalchemy.orm import Session

from app.models.tool_connector import ToolConnection
from app.services.tool_connectors import credentials
from app.utils.crypto import decrypt_value, encrypt_value

logger = logging.getLogger(__name__)

#: The arguments of ``oauth.revoke``: endpoint, client id, token, client secret, auth method.
Grant = tuple[str, str | None, str | None, str | None, str | None]


def copy_grants(db: Session, user_id: uuid.UUID) -> list[Grant]:
    """What to revoke, read under each row's lock: a refresh in flight ends first, so the
    token copied is the rotated one. A server with no revocation endpoint has nothing to ask."""
    try:
        rows = (
            db.query(
                ToolConnection.oauth_meta, ToolConnection.client_id, ToolConnection.refresh_token,
                ToolConnection.access_token, ToolConnection.client_secret,
            )
            .filter(ToolConnection.user_id == user_id, ToolConnection.auth_kind == "oauth")
            .with_for_update().all()
        )
        return [
            (meta["revocation_endpoint"], client_id, refresh or access, secret, meta.get("token_endpoint_auth_method"))
            for meta, client_id, refresh, access, secret in rows
            if (meta or {}).get("revocation_endpoint") and (refresh or access)
        ]
    except Exception:
        logger.error("Could not read an account's connector grants to revoke them", exc_info=True,
                     extra={"failure_kind": "tool_connector_revoke_read", "user_id": str(user_id)})
        return []


def enqueue_revoke(grant: Grant) -> None:
    try:
        from app.tasks.tool_connector_revoke import revoke_tool_grant

        credentials.require_key()  # with no key ``encrypt_value`` would hand the token back as it is
        revoke_tool_grant.delay(encrypt_value(json.dumps(grant)))
    except Exception:
        logger.error("Queueing a connector's revoke failed", exc_info=True,
                     extra={"failure_kind": "tool_connector_revoke_enqueue"})


def unseal(sealed: str) -> Grant:
    return tuple(json.loads(decrypt_value(sealed)))
