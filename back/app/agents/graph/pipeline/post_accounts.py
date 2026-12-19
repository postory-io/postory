"""The accounts a post goes to (``post_accounts``) and the chat's own (``chat_accounts``).

A light module: no writer, model or litellm in its import chain, so the Format button, MCP
``format`` and ``POST /api/v1/posts/{id}/format`` read a post's accounts without loading the
agent's model stack into the site's process. ``network_edit`` and ``versions``
read them from here.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

from app.agents.shared.networks import canonical_platform
from app.services.sessions.accounts import CONTEXTS_KEY, chat_account_ids

Account = tuple[str, Optional[str], Any]


def chat_accounts(state: Mapping[str, Any]) -> list[tuple[str, Optional[str], Mapping[str, Any]]]:
    """(id, platform, context) of every account of the chat, the main one first."""
    ids = chat_account_ids(state)
    if not ids:
        return []
    contexts = state.get(CONTEXTS_KEY) or {}
    accounts = [(ids[0], state.get("social_connection_platform"), state.get("_social_connection_data") or {})]
    for account_id in ids[1:]:
        context = contexts.get(account_id)
        if isinstance(context, Mapping):
            accounts.append((account_id, context.get("platform"), context))
    return accounts


def post_accounts(state: Any, post: dict, contexts: bool = True) -> list[Account]:
    """(id, platform, context) of every account ``post`` goes to, its main one first: the card's
    accounts (``post_limits.card_account_ids``) — a post that follows the chat carries the
    chat's accounts (``sessions/account_set``; a bare card in a chat never pinned reads them too,
    ``account_set.legacy_chat_accounts``). An account the chat does not hold takes its platform
    from the user's connected accounts and its context loaded as a create turn's destination's (with
    ``contexts``); the chat's main one, its block without one, its Mastodon server's limit."""
    from app.agents.tools.post_limits import card_account_ids, server_limit

    from app.services.sessions.account_set import legacy_chat_accounts

    by_id = {str(a[0]): a for a in chat_accounts(state)}
    ids = card_account_ids(state, post) + legacy_chat_accounts(state, post)
    accounts: list[Account] = []
    for account_id in dict.fromkeys(ids):
        if account_id in by_id:
            cid, platform, context = by_id[account_id]
            if not context.get("text_limit") and (limit := server_limit(state, cid, platform)):
                context = {**context, "text_limit": limit}
            accounts.append((cid, platform, context))
            continue
        accounts.append(outside_account(state, account_id, contexts))
    return accounts


def outside_account(state: Any, account_id: str, contexts: bool = True) -> Account:
    """An account the chat does not hold: its platform from the user's connected accounts, its
    context loaded as a create turn's destination's."""
    from app.agents.shared.connected_accounts import connected_accounts

    connected = next((a for a in connected_accounts(state) if str(a.get("id")) == account_id), {})
    context: Any = {}
    if contexts and state.get("_user_id"):
        from app.agents.graph.pipeline.destination_account import _load_context

        context = _load_context(state, account_id)
    platform = canonical_platform(connected.get("platform") or context.get("platform"))
    if connected.get("username") and not (context or {}).get("username"):
        context = {**(context or {}), "username": connected.get("username")}
    return account_id, platform, context
