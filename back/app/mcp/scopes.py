"""The MCP permission vocabulary — one home for every scope name and rule.

A leaf module on purpose: ``registry``, ``auth``, ``oauth_provider``, the
consent route and ``services/mcp_grants`` all need these names, and several of
them import each other, so the constants cannot live in any one of them.

The four rows the user sees (consent page and Settings → MCP, same order):

1. **Postory drafts** — ``postory:read`` + ``postory:drafts``. Always granted to
   a new connection: an AI app that cannot create a draft cannot do anything
   useful here, and publishing starts from a draft. ``postory:read`` is still
   its own scope because it is what every token and grant must carry (the SDK's
   bearer middleware requires it), and because grants made before 2026-09-13
   may hold it without ``postory:drafts``.
2. **Publish & schedule** — ``postory:publish``. Optional. Needs
   ``postory:drafts`` as well (``PREREQUISITES``). ``OFFER_WITH`` puts it on
   the consent page for any app that may draft: a registration narrower than
   the product's vocabulary must not silently remove a permission from the
   page. claude.ai registering ``postory:read`` alone made
   publishing unreachable for every connector it created — the row never
   rendered at consent, the checkbox never appeared in Settings, and no
   reconnect could recover it.
3. **Read your channel data** — ``postory:data``: the saved posts, replies and
   replies to them. Optional. Before 2026-09-13 this was part of
   ``postory:read``; ``LEGACY_READ_IMPLIES`` is how the old meaning is kept for
   credentials and registrations minted under it.
4. **Refresh channel data** — ``postory:import``: refreshing an account's
   posts and the replies people left on them from X, Threads and Bluesky into
   Postory, 1 credit a refresh, and rebuilding an account's writing profile,
   1 credit (``refresh_voice_profile``). Optional. Needs ``postory:data`` as well
   (``PREREQUISITES``): an app that may refresh the archive but not read it
   makes no sense. ``OFFER_WITH`` is how an app registered before this row
   existed is still OFFERED it — nothing is granted without the consent box or
   the Settings checkbox.
"""

from __future__ import annotations

from typing import Iterable

SCOPE_READ = "postory:read"
SCOPE_DRAFTS = "postory:drafts"
SCOPE_PUBLISH = "postory:publish"
SCOPE_DATA = "postory:data"
SCOPE_IMPORT = "postory:import"

#: Every scope a DCR client may register for, in the canonical order grants are
#: stored in. Also what the OAuth metadata advertises as ``scopes_supported``.
MCP_SCOPES = [SCOPE_READ, SCOPE_DRAFTS, SCOPE_PUBLISH, SCOPE_DATA, SCOPE_IMPORT]

#: Required on every token and grant (the bearer middleware's backstop).
BASE_SCOPE = SCOPE_READ

#: Granted to every new connection whether or not a box was ticked — the
#: "Postory drafts" row, which the user cannot deselect.
REQUIRED_SCOPES = (SCOPE_READ, SCOPE_DRAFTS)

#: The rows a user may switch off, at consent and in Settings.
OPTIONAL_SCOPES = (SCOPE_PUBLISH, SCOPE_DATA, SCOPE_IMPORT)

#: The product words for each scope — the row label the user actually sees
#: (``front/src/components/mcp/permissions.ts``, ``locales/en.json``), kept
#: byte-identical to en.json's ``mcp.scope.*.label``
#: (``tests/unit/mcp/test_scope_labels_match_front.py``). A refusal names the row someone has to find on the AI
#: apps page, never the scope id (``registry.require_scope``); the id still
#: rides on the error as ``required_scope`` for the agent.
SCOPE_LABELS: dict[str, str] = {
    SCOPE_READ: "Postory drafts",
    SCOPE_DRAFTS: "Postory drafts",
    SCOPE_PUBLISH: "Publish & schedule posts to your connected channels",
    SCOPE_DATA: "Read your channel data",
    SCOPE_IMPORT: "Refresh channel data",
}

#: A tool behind the key scope also needs these. Publishing acts on a draft
#: (``publish_guards.PUBLISHABLE_STATUSES``), so a connection that may publish but
#: not draft is not one the product offers any more. Importing writes the
#: archive ``postory:data`` reads, so the same holds there.
PREREQUISITES: dict[str, tuple[str, ...]] = {
    SCOPE_PUBLISH: (SCOPE_DRAFTS,),
    SCOPE_IMPORT: (SCOPE_DATA,),
}

#: A scope that makes another one worth OFFERING on the consent page. Unlike
#: ``LEGACY_READ_IMPLIES`` this is not about an old meaning of a scope: it is
#: how a client registered before ``postory:import`` existed can still be shown
#: the row — ``services/mcp_grants.grantable_scopes`` derives a grant's ceiling
#: from ``connection_request(registered scope)``, so the box appears in Settings
#: without a fresh DCR registration. Offered, never granted: the user ticks it.
#:
#: ``SCOPE_DRAFTS -> SCOPE_PUBLISH`` is the same rule for the row that matters
#: most: an app that may draft is an app the consent page shows the publish row
#: to, because a registration narrower than the product's vocabulary must not
#: silently remove a permission from the page. ``connection_request`` adds
#: ``REQUIRED_SCOPES`` before this loop runs, so every client carrying
#: ``postory:read`` reaches it — including one that registered for
#: ``postory:read`` and nothing else, which is what claude.ai did on
#: 2026-09-20 and what made publishing unreachable with no reconnect that
#: could recover it.
OFFER_WITH: dict[str, tuple[str, ...]] = {
    SCOPE_DRAFTS: (SCOPE_PUBLISH,),
    SCOPE_DATA: (SCOPE_IMPORT,),
}

#: What ``postory:read`` meant before ``postory:data`` split out of it.
LEGACY_READ_IMPLIES = (SCOPE_DATA,)

#: JWT claim stamped on access tokens minted with this vocabulary. A token
#: without it was minted when ``postory:read`` still carried the archive, so
#: its ceiling is widened by ``LEGACY_READ_IMPLIES`` — and ONLY such a token:
#: a new token that lacks ``postory:data`` was narrowed on purpose.
SCOPE_VOCAB_CLAIM = "scv"
SCOPE_VOCAB_VERSION = 2


def canonical(scopes: Iterable[str]) -> list[str]:
    """Known scopes in ``MCP_SCOPES`` order, then anything unknown as given."""
    wanted = list(dict.fromkeys(scopes))
    known = [scope for scope in MCP_SCOPES if scope in wanted]
    return known + [scope for scope in wanted if scope not in MCP_SCOPES]


def with_legacy_read(scopes: Iterable[str]) -> list[str]:
    """A pre-split scope list with ``postory:read``'s old meaning spelled out."""
    wanted = list(scopes)
    if SCOPE_READ in wanted:
        wanted += [scope for scope in LEGACY_READ_IMPLIES if scope not in wanted]
    return canonical(wanted)


def connection_request(scopes: Iterable[str]) -> list[str]:
    """What a DCR registration or an authorize request is taken to ask for.

    A request that carries ``postory:read`` gets the required drafts scope and
    the legacy archive scope added. Both are shown to the user on the consent
    page before anything is granted — the archive row as a box they can untick,
    drafts as the always-on row — so this widens what may be OFFERED, never
    what is granted without a person seeing it. A request without
    ``postory:read`` is left alone so the provider can refuse it.

    ``OFFER_WITH`` runs last, after the legacy widening and after
    ``REQUIRED_SCOPES``, so a request that ends up carrying ``postory:data`` —
    directly or because it asked in the old ``postory:read`` vocabulary — is
    offered ``postory:import`` too, and one that ends up carrying
    ``postory:drafts`` — which every request carrying ``postory:read`` does —
    is offered ``postory:publish``.
    """
    wanted = with_legacy_read(scopes)
    if SCOPE_READ in wanted:
        wanted = canonical(wanted + list(REQUIRED_SCOPES))
    offered = list(wanted)
    for key, extras in OFFER_WITH.items():
        if key in wanted:
            offered += [scope for scope in extras if scope not in offered]
    return canonical(offered)


def drop_unmet(scopes: Iterable[str]) -> list[str]:
    """The list with every scope whose ``PREREQUISITES`` are not all present
    removed, in canonical order.

    A grant that holds ``postory:import`` without ``postory:data`` is one where
    every import tool answers ``scope_required`` (``registry.require_scope``
    walks ``required_for``), so storing it would be a ticked box that does
    nothing. Applied where a scope list is decided — consent
    (``routes/mcp_oauth``) and the Settings PATCH
    (``services/mcp_grants.update_grant_scopes``) — rather than at read time, so
    what is stored is what is enforced.

    Iterated to a fixed point: dropping one scope can leave another's
    prerequisite unmet, with today's one-level chains as the trivial case.
    """
    kept = canonical(scopes)
    while True:
        allowed = [
            scope
            for scope in kept
            if all(req in kept for req in PREREQUISITES.get(scope, ()))
        ]
        if len(allowed) == len(kept):
            return allowed
        kept = allowed


def label(scope: str) -> str:
    """The row's product words, or the scope id if this list has no row for it."""
    return SCOPE_LABELS.get(scope, scope)


def required_for(scope: str) -> tuple[str, ...]:
    """Every scope a tool behind ``scope`` needs, prerequisites first."""
    return (*PREREQUISITES.get(scope, ()), scope)
