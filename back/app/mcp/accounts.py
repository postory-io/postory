"""Account scoping — the caller's own accounts, never anyone else's.

Split out of ``common.py``, when that module reached the 500-line
cap. The rule it carries is unchanged:

* an MCP caller only ever reaches its OWN accounts: X, Threads, Bluesky and
  LinkedIn Personal for accounts, drafts, publishing and the calendar
  (``publish_platforms()``, from the network registry; LinkedIn;
  a network in preview only for an admin or app
  reviewer); X, Threads and Bluesky for the archive — imports,
  listings, search, insights and the voice (``ARCHIVE_PLATFORMS``, S2: Postory
  reads nothing from LinkedIn); those three for received replies and answering
  them (``RECEIVED_PLATFORMS``, S4); X alone where a call names no scope
  (``X_ONLY``, the default). No call names another
  user, so there is no
  ``target_user`` parameter anywhere in the catalog and no branch here that
  could grow one.
* every account-scoped call — a listing read or a write — acts on exactly ONE
  account, in one order: the one
  ``connection_id`` names, else the user's default (``default_account``),
  else the user's only one; with two or more and neither, it is
  ``account_choice_required`` — the AI asks the user which and offers to make
  it the default, offering each account by its ``label`` ("@handle · X",
  ``default_account.label``), one option per account, never bare
  network names. The answer names the account (``acting_as``). Never a guess
  and never two archives in one answer. A tool addressed
  by a post, delivery or media id needs no ``connection_id`` — the id fixes
  the account.
* the failures these raise: ``no_x_account`` / ``no_account``,
  ``unsupported_platform`` (an X-only tool named a Threads or Bluesky account),
  ``account_choice_required`` (with the accounts to choose from) and
  ``not_found`` — every one the same ``{code, message}`` body. The registry
  answers the first three as a normal result, not a tool error: a state the
  user fixes or a fact about the tool (``errors.SETUP_STATES``).

A channel paused until paid for (past the user's paid channel count) is left
out of every read and every write — ``owned_connections`` never returns it, so
here it does not exist and its id is ``not_found``; only Settings → Channels
shows it, to pay for or remove it. A
needs-reconnect account still reads: the archive is the user's own data.

Callers spell these names through ``common`` (``common.read_connections`` and
friends); ``common`` re-exports every one of them.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Optional
from uuid import UUID

from app.mcp import default_account, identity, networks
from app.mcp.auth import McpCaller
from app.mcp.errors import McpFailure
from app.mcp.links import accounts_url
from app.services.x_data.classify import platform_streams
from app.services.x_import_mcp import owned_connections

#: The default scope's platform: a call that names no ``platforms`` reaches X
#: alone. Received replies cover all three platforms.
PLATFORM = "x"
X_ONLY: tuple[str, ...] = (PLATFORM,)


def publish_platforms() -> tuple[str, ...]:
    """What accounts, drafts, media, publishing, scheduling and the calendar reach
    in THIS call: every network a new post may target, from the
    network registry — X, Threads, Bluesky and LinkedIn Personal,
    and a network in preview for an admin or app reviewer; a
    paused network is not one. Read per call (``networks.publish_platforms``,
    the call's ``registry.acting_user``); was a module constant, public networks only,
    so an admin's draft on a preview network was ``unsupported_platform``."""
    return networks.publish_platforms()


#: What the archive tools reach: the registry's ``archive``
#: capability, for whom THIS call acts — a network in preview (Instagram,
#: Facebook) only for an admin or app reviewer (``networks.ActingPlatforms``,
#: was computed once at import, public networks only).
ARCHIVE_PLATFORMS: Sequence[str] = networks.ActingPlatforms("archive")
#: What the received-replies tools and ``answer_replies`` reach:
#: the registry's ``replies`` capability, per call the same way.
RECEIVED_PLATFORMS: Sequence[str] = networks.ActingPlatforms("replies")


def platform_name(platform: Optional[str]) -> str:
    """A platform's name in our own sentences: its registry entry's."""
    return networks.name(platform)


def stream_platforms(streams) -> tuple[str, ...]:
    """The archive platforms that walk every one of ``streams`` (X when none)."""
    wanted = set(streams)
    return tuple(
        p for p in ARCHIVE_PLATFORMS if wanted <= set(platform_streams(p))
    ) or X_ONLY


def _names(platforms, conj: str = "and") -> str:
    return networks.names(platforms, conj)


#: THE refusal for an unnamed account when the user has several and no default
#: — one for reads and writes alike. Our own words only: the accounts to choose
#: from travel as a separate ``accounts`` field (``errors`` rule 5).
ACCOUNT_CHOICE_CODE = "account_choice_required"
ACCOUNT_CHOICE_MESSAGE = (
    "The user has 2+ connected accounts, no default account, and named none. "
    "Nothing was done."
)


#: How the AI asks: every account by its own
#: ``label`` ("@handle · X"), one option per account, so two X accounts read
#: apart; never bare network names ("X only", "all three"). Fixed words: the
#: labels themselves ride in the structured ``accounts`` field. Shared with
#: ``list_accounts.write_choice``.
CHOICE_ASK = (
    "Ask the user which account, one option per account, each named by its "
    'exact label from accounts ("all of them" only as an extra option)'
)
#: The offer to keep the answer, only when the user has no default at all
#: (a default off this tool's platforms is theirs to keep).
CHOICE_OFFER = ", and offer to make the pick their default (set_default_account)"
CHOICE_ACT = (
    ". Act only for the picked account(s), all only if the user says so; pass "
    "its connection_id (a draft: every pick in one connection_ids, one draft)."
)
ACCOUNT_CHOICE_HINT = CHOICE_ASK + CHOICE_OFFER + CHOICE_ACT
ACCOUNT_CHOICE_HINT_HAS_DEFAULT = CHOICE_ASK + CHOICE_ACT


def account_choice(connections, *, has_default: bool = False) -> McpFailure:
    """``account_choice_required`` over ``connections``: the accounts (each
    with its ``label``), and that a default can be set."""
    return McpFailure(
        ACCOUNT_CHOICE_MESSAGE,
        code=ACCOUNT_CHOICE_CODE,
        accounts=[default_account.account_ref(c) for c in connections],
        can_set_default=True,
        hint=ACCOUNT_CHOICE_HINT_HAS_DEFAULT if has_default else ACCOUNT_CHOICE_HINT,
        hint_id="account_choice.has_default" if has_default else "account_choice",
    )


def connections_for(db, caller: McpCaller, platforms: tuple[str, ...] = X_ONLY):
    """The caller's connections on ``platforms``, oldest first. Worker thread.

    Any token state: a connection whose token expired still owns an archive,
    and refusing to read it would make "reconnect" the answer to a question
    about data we already hold.
    """
    if tuple(platforms) == X_ONLY:
        connections = owned_connections(db, caller.user_id, platform=PLATFORM)
    else:
        wanted = set(platforms)
        connections = [
            c for c in owned_connections(db, caller.user_id) if c.platform in wanted
        ]
    if len(connections) == 1:
        # Sole account: `acting_as` for free, for the tools that never resolve
        # one (`list_drafts`, single-account `list_accounts`).
        identity.noted(connections[0])
    return connections


def x_connections(db, caller: McpCaller):
    """The caller's X connections, oldest first (the X-only products)."""
    return connections_for(db, caller, X_ONLY)


def publish_connections(db, caller: McpCaller):
    """The caller's connections on the publishing platforms, oldest first."""
    return connections_for(db, caller, publish_platforms())


def _require_connections(db, caller: McpCaller, platforms: tuple[str, ...] = X_ONLY):
    connections = connections_for(db, caller, platforms)
    if not connections:
        from app.mcp.gates import require_plan
        from app.models.user import User

        # In view mode the next step is the trial, not a connection it cannot make.
        require_plan(db.get(User, caller.user_id))
    if not connections and tuple(platforms) != X_ONLY:
        url = accounts_url()
        raise McpFailure(
            f"No {_names(platforms, 'or')} account is connected to this Postory "
            "account.",
            code="no_account",
            connect_url=url,
            hint=f"The user connects an account at {url}.",
        )
    if not connections:
        # Only the user can connect an account, so the refusal carries the page
        # that does it and the instruction to send them there (`reconnect`).
        url = accounts_url()
        raise McpFailure(
            "No X account is connected to this Postory account yet.",
            code="no_x_account",
            connect_url=url,
            hint=(
                f"This needs the user's own X account: they connect it at {url}. "
            ),
        )
    return connections


def _require_x_connections(db, caller: McpCaller):
    return _require_connections(db, caller, X_ONLY)


def _one_account(
    db,
    caller: McpCaller,
    connection_id: Optional[UUID],
    *,
    platforms: tuple[str, ...] = X_ONLY,
):
    """The ONE account (on ``platforms``) a call acts on, or the refusal that names the choice.

    For reads and writes alike: the named
    account (owned, on ``platforms``), else the user's default when it is on
    ``platforms``, else the user's only account there, else
    ``account_choice_required``. ``identity.noted`` puts the handle in the
    answer's ``acting_as``.

    A read with 2+ accounts and none named asks too, rather than guessing:
    the answer, once saved as the default, settles it for good.
    """
    connections = _require_connections(db, caller, platforms)
    if connection_id is not None:
        return _one_of(db, caller, connections, connection_id, platforms)
    if len(connections) == 1:
        # The default can only be this one or off these platforms: no lookup.
        return identity.noted(connections[0])
    wanted = default_account.stored_id(db, caller.user_id)
    chosen = next((c for c in connections if c.id == wanted), None)
    if chosen is not None:
        return identity.noted(chosen)
    raise account_choice(connections, has_default=wanted is not None)


def require_account_named(
    db, caller: McpCaller, platforms: tuple[str, ...] = X_ONLY
) -> bool:
    """Whether a call must name its account: two or more on ``platforms``.

    For a tool whose unnamed form is legitimate with fewer — ``list_drafts``
    serves a user with no account at all — so it can decide whether to
    resolve an account before ``read_connections`` would refuse.
    """
    return len(connections_for(db, caller, platforms)) > 1


def _current_tool() -> str:
    return identity.current_tool() or "This tool"


def _one_of(db, caller: McpCaller, connections, connection_id: UUID, platforms=X_ONLY):
    """The named connection, or the error that says why it is not usable."""
    for conn in connections:
        if conn.id == connection_id:
            return identity.noted(conn)
    # Owned but on a platform this tool does not read → a distinct code,
    # because "not found" would send an agent looking for a typo when the real
    # answer is a fact about the tool. Our own words: the tool's name and the
    # platform's, never the handle.
    other = [
        c
        for c in owned_connections(db, caller.user_id)
        if c.id == connection_id and c not in connections
    ]
    # The answer is about the named account, never one noted while listing.
    identity.forget()
    if other:
        # Named, so the answer and the audit row carry its platform: an X-only
        # tool asked about a Threads account is what the usage audit counts.
        identity.noted(other[0])
        _require_network_open(db, caller, other[0].platform)
        # A call scoped by a capability (the archive, replies) the account's
        # network does not take: the registry's own refusal —
        # `capability_unsupported` in the copy table's words,
        # 422 on REST — raised as OUR refusal, so an MCP tool and the chat
        # tools that reuse this path answer it, never crash on a web
        # exception (S7-T1: a Home-chat turn on a LinkedIn
        # channel did).
        capability = getattr(platforms, "capability", None)
        provider = networks.provider(other[0].platform)
        if (provider is not None and provider.paused and not capability
                and set(platforms) == set(publish_platforms())):
            # A call that writes, publishes or schedules: the network's pause is
            # the truth, never "works with other accounts".
            raise McpFailure(
                f"Publishing to {provider.network_name} is paused.",
                code="network_paused", platform=other[0].platform,
            )
        if capability and provider is not None:
            from app.services.networks.capability_gate import capability_refusal

            state = provider.capability_state(other[0], capability)
            if state != "available":
                refusal = capability_refusal(other[0], capability, state)
                raise McpFailure(str(refusal.detail), code=refusal.code, **refusal.fields)
        does = (
            "reads X accounts' data"
            if tuple(platforms) == X_ONLY
            else f"works with {_names(platforms)} accounts"
        )
        raise McpFailure(
            f"{_current_tool()} {does}; this connection is a "
            f"{platform_name(other[0].platform)} account.",
            code="unsupported_platform",
            platform=other[0].platform,
            # The networks this call takes; REST says it in a route's words
            # (`v1_rest_text`, message_id), MCP names its tool.
            works_with=list(platforms),
            message_id="unsupported_platform",
        )
    # A mistyped connection_id is recovered only through list_accounts, so the
    # answer names it.
    raise McpFailure(
        "That account is not connected to this Postory account.",
        code="not_found",
        hint="list_accounts returns the connection_id of every connected account.",
        hint_id="account_ids",
    )


def _require_network_open(db, caller: McpCaller, platform: Optional[str]) -> None:
    """A named account on a network in preview, for a user it is not open to:
    ``network_not_available`` (``registry.network_available``)."""
    from app.mcp.errors import Denied
    from app.models.user import User
    from app.services.networks.registry import (
        NETWORK_NOT_AVAILABLE, PROVIDERS, network_available, open_to_everyone,
    )

    provider = PROVIDERS.get(platform or "")
    if provider is None or open_to_everyone(provider):
        return
    if not network_available(db.get(User, caller.user_id), platform):
        raise Denied(
            "This network is not available to this Postory account yet.",
            code=NETWORK_NOT_AVAILABLE, network=platform,
        )


def require_network_open(platform: Optional[str]) -> None:
    """A ``platform`` argument naming a network in preview, in a call by a user
    it is not open to (``registry.acting_user``): ``network_not_available``,
    as for a named account (``_require_network_open``). Anything else passes."""
    from app.mcp.errors import Denied
    from app.services.networks.registry import (
        NETWORK_NOT_AVAILABLE, PROVIDERS, acting_user, network_available,
    )

    provider = PROVIDERS.get(platform or "")
    if provider is None or network_available(acting_user(), platform):
        return
    raise Denied(
        "This network is not available to this Postory account yet.",
        code=NETWORK_NOT_AVAILABLE, network=platform,
    )


def read_connections(
    db,
    caller: McpCaller,
    connection_id: Optional[UUID] = None,
    *,
    platforms: tuple[str, ...] = X_ONLY,
):
    """The connection (on ``platforms``) a call covers, as a one-item list.

    Still exactly ONE account (``_one_account``): a read over every account used
    to be the default, and an agent asked about "my posts" answered from two
    people's archives at once. There is no all-accounts form; an agent that
    needs both calls once per account.

    A list, not the connection, because every caller walks it.
    """
    return [_one_account(db, caller, connection_id, platforms=platforms)]


def merged_read_connections(
    db,
    caller: McpCaller,
    connection_id: Optional[UUID] = None,
    *,
    platforms: tuple[str, ...] = X_ONLY,
):
    """``read_connections``, except that 2+ accounts with none named and no
    default answer with EVERY account (on ``platforms``) instead of
    ``account_choice_required``.

    For ``list_scheduled``: "show my calendar" cost
    the user a question first, and a daily brief took one call per account. A
    calendar is one queue across accounts, as the app's week is: every row
    names its account and the card draws each row's face. And for the three
    archive searches: a model looking for context
    while writing ("three posts on X, Bluesky and LinkedIn") got
    ``account_choice_required`` mid-ask; a search ranks every archive's hits
    together, each naming its account. The named account and the default
    still win, as for every read; every write and the other reads still
    refuse (``_one_account``).
    """
    try:
        return read_connections(db, caller, connection_id, platforms=platforms)
    except McpFailure as exc:
        if connection_id is not None or exc.code != ACCOUNT_CHOICE_CODE:
            raise
    return _require_connections(db, caller, platforms)


def x_connection_by_id(db, caller: McpCaller, connection_id: UUID):
    """The caller's X connection with this id — an ownership and X-only CHECK.

    For a tool addressed by a row that already names its account (a scheduled
    delivery, a publish task): the id is never absent, so the several-accounts
    rule does not apply, and routing it through ``read_connections`` would make
    the check depend on how many accounts the user has.
    """
    return _one_of(db, caller, _require_x_connections(db, caller), connection_id)


def archive_connection_by_id(db, caller: McpCaller, connection_id: UUID):
    """``x_connection_by_id`` over the archive platforms — an import token or a
    run that already names its account."""
    return _one_of(
        db, caller, _require_connections(db, caller, ARCHIVE_PLATFORMS), connection_id,
        ARCHIVE_PLATFORMS,
    )


def publish_connection_by_id(db, caller: McpCaller, connection_id: UUID):
    """``x_connection_by_id`` over the publishing platforms — a delivery or a
    draft that already names its account."""
    platforms = publish_platforms()
    return _one_of(
        db, caller, _require_connections(db, caller, platforms), connection_id, platforms,
    )


def read_scope_connections(
    db,
    caller: McpCaller,
    connection_id: Optional[UUID] = None,
    platforms: tuple[str, ...] = X_ONLY,
) -> tuple[list, list[UUID], Optional[dict]]:
    """``read_scope`` for a caller that also needs the connection ROWS.

    The freshness block is computed off the connection, and re-resolving the scope in the same session to get it would
    repeat the account query. One resolution, three views of it.

    The account resolves as every call's does (``_one_account``).
    """
    scoped = read_connections(db, caller, connection_id, platforms=platforms)
    ids = [c.id for c in scoped]
    return scoped, ids, (handles_for(scoped) if len(ids) > 1 else None)


def read_scope(
    db,
    caller: McpCaller,
    connection_id: Optional[UUID] = None,
    platforms: tuple[str, ...] = X_ONLY,
) -> tuple[list[UUID], Optional[dict]]:
    """``(connection_ids, handles)`` for a READ.

    One account in scope, always (``read_connections``), so ``handles`` is
    ``None`` and no item carries ``handle``. The shape is kept because the
    ``x_import_mcp`` listings still take a list of ids and an optional map.
    """
    _scoped, ids, handles = read_scope_connections(db, caller, connection_id, platforms)
    return ids, handles


def resolve_read_scope(
    db, caller: McpCaller, connection_id: Optional[UUID] = None
) -> list[UUID]:
    """Which X connection a READ covers (``_one_account``)."""
    return read_scope(db, caller, connection_id)[0]


def resolve_write_target(
    db,
    caller: McpCaller,
    connection_id: Optional[UUID] = None,
    *,
    platforms: tuple[str, ...] = X_ONLY,
):
    """The ONE account (on ``platforms``) a write targets, or the refusal. A saved
    draft's publish or schedule picks by ``draft_accounts.send_target``."""
    return _one_account(db, caller, connection_id, platforms=platforms)


def handles_for(connections) -> dict[UUID, Optional[str]]:
    """``{connection_id: handle}`` — what stamps ``handle`` onto an item."""
    return {c.id: c.platform_username for c in connections}
