"""A Studio chat's accounts: the main one and up to four more.

State keys, written by session creation and every send (``create.py``, ``chat.py``):

- ``social_connection_id`` (+ platform, username, avatar, ``_social_connection_data``)
  stays the main account: about twenty readers know only it.
- ``social_connection_ids``: every account of the chat, the main one first.
- ``_account_contexts``: ``{id: context}`` for the extra accounts — the same block
  as ``_social_connection_data`` plus the facts a network version is written to
  (platform, handle, text limit, whether it can thread). Read by
  ``agents/graph/pipeline/versions.py``.

The chat's accounts are "Write for": the default a new post is written for. Each post owns its own
accounts; a change of the default goes through ``account_set.set_default``, which moves no post.

Ids are the user's own connections only, de-duplicated in the order given; an id
that is not theirs (or no longer connected) is dropped, never an error. An account
on a network the user may not use (a preview one, ``registry.network_available``)
is refused, never dropped: :func:`require_accounts_open`.
"""

from __future__ import annotations

import logging
from typing import Any, Iterable, Mapping
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services.session_connection_state import build_social_connection_state

logger = logging.getLogger(__name__)

#: How many accounts one chat writes for (the request schemas' ``max_length``).
MAX_CHAT_ACCOUNTS = 10

IDS_KEY = "social_connection_ids"
CONTEXTS_KEY = "_account_contexts"
#: How many network versions this turn wrote (versions.py adds, each send resets it,
#: the run's agent_requests row bills it: CREDIT_COST_NETWORK_VERSION each).
NETWORK_VERSIONS_KEY = "_network_versions"


def resolve_accounts(
    db: Session, user: User, ids: Iterable[Any], *, include_paused: bool = False,
) -> list[SocialConnection]:
    """The user's connections among ``ids``, in the order given, each once, at most five; one paused
    past the plan's channels only with ``include_paused`` (a caller that refuses it by name)."""
    wanted: list[str] = []
    for raw in ids or []:
        key = str(raw)
        if _is_uuid(key) and key not in wanted:
            wanted.append(key)
    wanted = wanted[:MAX_CHAT_ACCOUNTS]
    if not wanted:
        return []
    rows = (
        db.query(SocialConnection)
        .filter(SocialConnection.user_id == user.id, SocialConnection.id.in_([UUID(k) for k in wanted]))
        .all()
    )
    from app.services.plan_limits import paused_connection_ids

    # Paused past the plan's channels: no account of the chat's.
    paused = set() if include_paused else paused_connection_ids(db, user.id)
    by_id = {str(row.id): row for row in rows if row.id not in paused}
    return [by_id[key] for key in wanted if key in by_id]


def require_accounts_open(user: User, connections: Iterable[SocialConnection]) -> None:
    """Refuse a chat or a turn for an account on a network in preview the user may
    not use: 403 ``network_not_available``, as every other entry
    point. One such account refuses the whole list, as publishing does."""
    from app.services.networks.registry import require_network_available

    for connection in connections:
        require_network_available(user, connection.platform)


def _is_uuid(value: str) -> bool:
    try:
        UUID(value)
    except ValueError:
        return False
    return True


def account_context(db: Session, connection: SocialConnection, user: User) -> dict[str, Any]:
    """One extra account's block: its settings and the network facts its version needs."""
    from app.services.networks.registry import PROVIDERS

    context = build_social_connection_state(db, connection, user)
    provider = PROVIDERS.get(connection.platform or "")
    context.update({
        "platform": connection.platform,
        "username": connection.platform_username,
        "text_limit": provider.text.advise_limit(connection) if provider else None,
        "thread_state": provider.capability_state(connection, "thread") if provider else "unsupported",
    })
    return context


def primary_fields(connection: SocialConnection | None) -> dict[str, Any]:
    """The main account's state keys (all None to clear it)."""
    return {
        "social_connection_id": str(connection.id) if connection else None,
        "social_connection_platform": connection.platform if connection else None,
        "social_connection_username": connection.platform_username if connection else None,
        "social_connection_avatar_url": connection.platform_avatar_url if connection else None,
    }


def accounts_state(db: Session, user: User, connections: list[SocialConnection]) -> dict[str, Any]:
    """``social_connection_ids`` and ``_account_contexts`` for these accounts (main first).

    The main account's own keys are the caller's: both callers already write them.
    """
    return {
        IDS_KEY: [str(c.id) for c in connections],
        CONTEXTS_KEY: {str(c.id): account_context(db, c, user) for c in connections[1:]},
    }


def chat_account_ids(state: Mapping[str, Any]) -> list[str]:
    """Every account of the chat, the main one first; an older chat holds only its main one."""
    ids = [str(i) for i in state.get(IDS_KEY) or [] if i]
    primary = state.get("social_connection_id")
    if primary and (not ids or ids[0] != str(primary)):
        ids = [str(primary), *[i for i in ids if i != str(primary)]]
    if not primary:
        return []
    return ids


__all__ = [
    "CONTEXTS_KEY",
    "IDS_KEY",
    "MAX_CHAT_ACCOUNTS",
    "NETWORK_VERSIONS_KEY",
    "account_context",
    "accounts_state",
    "chat_account_ids",
    "primary_fields",
    "require_accounts_open",
    "resolve_accounts",
]
