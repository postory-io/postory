"""The user's connected accounts as the agent reads them — every one, not only the chat's.

The chat's own accounts (``services/sessions/accounts``) are what a post is written
for; the user may have more connected on Channels. A turn needs the whole list when
the user asks which accounts they have (the consultant's account line),
names a network the chat has no account on ("a post for Threads", A4), or has
none chosen or connected (the reply says which, A7).

Read once per turn: ``routing.domain_entry`` reads it afresh, in a thread (a model's
instruction sees a read-only state and could not keep it; the turn loop is shared),
so an account connected since the last turn is seen; elsewhere it is read on
first use. One indexed query, the
``GET /api/accounts`` order (``connectors.read.connections_for_list``), publishing
networks only (``studio_plan.studio_platforms``: a preview one for an admin or reviewer).
"""

from __future__ import annotations

import logging
from typing import Any, Optional
from uuid import UUID

logger = logging.getLogger(__name__)

#: ``[{"id", "platform", "username"}]`` of every account the user has connected (one whose limit is its own,
#: an X or Mastodon account's, with its ``text_limit``), or None until read this turn.
CONNECTED_ACCOUNTS_KEY = "_connected_accounts"


def load_connected_accounts(user_id: Any) -> list[dict[str, Optional[str]]]:
    """The user's publishing accounts, in their accounts' own order (one query)."""
    from app.database import SessionLocal
    from app.services.connectors.read import connections_for_list
    from app.models.user import User
    from app.services.studio_plan import studio_platforms

    try:
        uid = UUID(str(user_id))
    except (TypeError, ValueError):
        return []
    db = SessionLocal()
    try:
        platforms = studio_platforms(db.get(User, uid))
        return [
            {"id": str(row.id), "platform": row.platform, "username": row.platform_username, **_own_limit(row)}
            for row in connections_for_list(db, uid)
            if row.platform in platforms
        ]
    finally:
        db.close()


def _own_limit(row: Any) -> dict:
    """The ``text_limit`` of an account whose limit is its own — X's, by its tier; Mastodon's, its server's — from
    its row, as its context reads it (``sessions.accounts.account_context``): ``post_limits`` then reads no database
    for an X account outside the chat, and an edit knows a Mastodon server's limit (
    ``post_limits.server_limit``). {} for a network with one limit."""
    from app.services.networks.registry import PROVIDERS

    provider = PROVIDERS.get(row.platform or "")
    if provider is None:
        return {}
    limit = provider.text.advise_limit(row)
    return {"text_limit": limit} if provider.text.premium_limit is not None or limit != provider.text.limit else {}


def connected_accounts(state: Any) -> list[dict[str, Optional[str]]]:
    """This turn's list, read on first use and kept in state for the turn.

    A read that fails is logged and answers [] for this call only (not kept), so a
    reply never claims the user has no account because the database blinked.
    """
    cached = state.get(CONNECTED_ACCOUNTS_KEY)
    if isinstance(cached, list):
        return cached
    user_id = state.get("_user_id")
    if not user_id:
        return []
    try:
        accounts = load_connected_accounts(user_id)
    except Exception:
        logger.exception("[AGENT] connected accounts read failed for user %s", user_id)
        return []
    try:
        state[CONNECTED_ACCOUNTS_KEY] = accounts
    except TypeError:
        pass  # a model's instruction reads a read-only view of state: not kept
    return accounts


def refresh_connected_accounts(state: Any) -> None:
    """Read this turn's list afresh (``routing.domain_entry``, off the loop), the chat's default rid of the
    accounts that are gone."""
    state[CONNECTED_ACCOUNTS_KEY] = None
    connected_accounts(state)
    drop_disconnected(state)


def drop_disconnected(state: Any) -> None:
    """The chat's default ("Write for", ``sessions/accounts``) without the accounts disconnected since: a chat
    from before the disconnect took them out, or a turn that wrote its older state back
    (``connectors.lifecycle._cleanup_session_state`` does the same at the disconnect). By the row's
    existence, never by this turn's list, which leaves out a network the user may not publish to now. Where the
    main account is gone, the chat's next live one is the main one and no post moves (``account_set.next_main``);
    none left, it is cleared. A post whose own main account is gone is taken off it
    (``account_set.off_gone_main``). A read that fails changes nothing."""
    from app.services.sessions.account_set import off_gone_main
    from app.services.sessions.accounts import CONTEXTS_KEY, IDS_KEY, primary_fields

    main = str(state.get("social_connection_id") or "")
    ids = [str(i) for i in state.get(IDS_KEY) or [] if i]
    contexts = state.get(CONTEXTS_KEY) or {}
    boards = {key: [p for p in state.get(key) or [] if isinstance(p, dict)] for key in ("posts", "archived_posts")}
    mains = [str(p["social_connection_id"]) for posts in boards.values() for p in posts
             if p.get("social_connection_id")]
    held = list(dict.fromkeys([*([main] if main else []), *ids, *contexts, *mains]))
    if not held or not state.get("_user_id"):
        return
    try:
        gone = _gone_ids(state.get("_user_id"), held)
        lost = {key for key, posts in boards.items() if any(str(p.get("social_connection_id")) in gone for p in posts)}
        marks = {str(cid) for key in lost for p in boards[key] for cid in p.get("per_connection_settings") or {}}
        live = marks - _gone_ids(state.get("_user_id"), sorted(marks)) if marks else set()
        delta = _next_main(state) if (not main or main in gone) and any(i not in gone for i in ids) else {}
    except Exception:
        logger.exception("[AGENT] the chat's accounts could not be checked for user %s", state.get("_user_id"))
        return
    for key, value in delta.items():
        state[key] = value
    if delta or not gone:
        return
    if any(i in gone for i in ids):
        state[IDS_KEY] = [i for i in ids if i not in gone]
    if any(i in gone for i in contexts):
        state[CONTEXTS_KEY] = {i: context for i, context in contexts.items() if i not in gone}
    if main in gone:
        for key, value in {**primary_fields(None), "_social_connection_data": None}.items():
            state[key] = value
    for key in lost:
        state[key] = [off_gone_main(p, live) if isinstance(p, dict) and str(p.get("social_connection_id")) in gone
                      else p for p in state[key]]
    logger.info("[AGENT] disconnected accounts taken out of the chat's default and its posts' mains: %s", sorted(gone))


def _gone_ids(user_id: Any, ids: list[str]) -> set[str]:
    """The ids among ``ids`` that are no longer an account of the user's (one query)."""
    from types import SimpleNamespace

    from app.database import SessionLocal
    from app.services.studio_plan_group import disconnected_ids

    db = SessionLocal()
    try:
        return set(disconnected_ids(db, SimpleNamespace(id=UUID(str(user_id))), ids))
    finally:
        db.close()


def _next_main(state: Any) -> dict[str, Any]:
    """``account_set.next_main`` of this chat."""
    from app.database import SessionLocal
    from app.models.user import User
    from app.services.sessions.account_set import next_main, user_account_ids

    db = SessionLocal()
    try:
        user = db.get(User, UUID(str(state.get("_user_id"))))
        return next_main(db, user, state, user_account_ids(db, user.id)) if user else {}
    finally:
        db.close()


def cached_connected_accounts(state: Any) -> list[dict[str, Optional[str]]]:
    """The list when this turn already read it, else [] — never a database read."""
    cached = state.get(CONNECTED_ACCOUNTS_KEY)
    return cached if isinstance(cached, list) else []


def connected_known(state: Any) -> bool:
    """Whether this turn's list was read (an empty one included)."""
    return isinstance(state.get(CONNECTED_ACCOUNTS_KEY), list)


def none_connected(state: Any) -> bool:
    """Whether the user is known to have no account connected (a list that could not be read is not that): they have
    no account picker — neither the composer's "Write for" nor a card's — and connect one first."""
    return not connected_accounts(state) and connected_known(state)


__all__ = [
    "CONNECTED_ACCOUNTS_KEY",
    "cached_connected_accounts",
    "connected_accounts",
    "connected_known",
    "drop_disconnected",
    "load_connected_accounts",
    "none_connected",
    "refresh_connected_accounts",
]
