"""Mention search: who a post on one account may ``@``-mention.

One entry for the web route (``api/routes/mentions.py``) and the MCP tool
(``mcp/tools_mentions.py``): the account's provider answers
(``networks/registry``: X — archive candidates then an exact handle check;
Bluesky — the public typeahead). A network whose ``mention_search`` is not
``available`` (Threads has no public search) answers its state and no results.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional
from uuid import UUID

from app.services.networks.mentions import MentionAccount, MentionCandidate
from app.services.networks.registry import PROVIDERS

#: The most results one search answers.
MAX_RESULTS = 10
#: The longest query read (a display name; a handle is far shorter).
MAX_QUERY_CHARS = 64


@dataclass(frozen=True)
class MentionSearch:
    connection_id: UUID
    platform: str
    state: str
    query: str
    results: list[MentionCandidate] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "connection_id": str(self.connection_id),
            "platform": self.platform,
            "state": self.state,
            "query": self.query,
            "results": [c.as_dict() for c in self.results],
        }


def clean_query(raw: Optional[str]) -> str:
    """The text after ``@``: trimmed, one leading ``@`` dropped, capped."""
    text = (raw or "").strip()
    if text.startswith("@"):
        text = text[1:]
    return text.strip()[:MAX_QUERY_CHARS]


def owned_connection(db, user_id: UUID, connection_id: UUID):
    """The user's connection, or None (another user's is not found either)."""
    from app.models.social_connection import SocialConnection

    return (
        db.query(SocialConnection)
        .filter(SocialConnection.id == connection_id, SocialConnection.user_id == user_id)
        .first()
    )


def mention_state(connection: Any) -> str:
    provider = PROVIDERS.get(connection.platform)
    if provider is None:
        return "unsupported"
    return provider.capability_state(connection, "mention_search")


async def search(
    db, connection: Any, query: Optional[str], limit: int = MAX_RESULTS, *, with_archive: bool = True,
    exact_lookup: bool = True,
) -> MentionSearch:
    """Candidates for ``query`` on ``connection`` (owned: the caller checked).
    ``with_archive`` False leaves the account's archive unread (an MCP caller
    without ``postory:data``). ``exact_lookup`` False skips a network's paid
    exact-handle check (X): the composer asks for it only after the user
    paused on a whole handle, never per typed prefix.

    Reads the connection's facts first and ends the read transaction before
    any network call (``backend.md``: no transaction across a provider call).
    """
    from app.services.loop_safe_locks import run_off_loop

    account = MentionAccount.of(connection, with_archive=with_archive)
    state = mention_state(connection)
    q = clean_query(query)
    # Ends the read (nothing is pending): a commit, not a rollback, which would
    # also drop what the caller's session flushed.
    await run_off_loop(db.commit)
    if state != "available" or not q:
        return MentionSearch(account.id, account.platform, state, q)
    limit = max(1, min(int(limit), MAX_RESULTS))
    results = await PROVIDERS[account.platform].search_mentions(
        db, account, q, limit, exact_lookup=exact_lookup,
    )
    return MentionSearch(account.id, account.platform, state, q, results[:limit])
