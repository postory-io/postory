"""The account a manage or schedule op names, outside the create turn: a save to
drafts on the account the user named (W1, f: "save this as a draft for my Bluesky account"),
the manage planner's ACCOUNTS block, and the accounts a schedule op acts on
(:func:`resolve_accounts`) with its "which one?" when a network with several accounts is named
and none picked. The network and the account's id are the planners' read, an account read
only by its id, the network's and handles' quotes checked against the user's own words;
never a silent draft or schedule on no account, on the chat's
in place of a named one, or on a planner's guess.
"""

from __future__ import annotations

import logging
from typing import Any, Mapping, Optional, Sequence

from app.agents.graph.pipeline.destination_account import MAIN, NONE, SEVERAL, _handle, account_pick
from app.agents.graph.pipeline.schedule_schemas import ScheduleOp
from app.agents.shared.connected_accounts import connected_accounts
from app.agents.shared.networks import canonical_platform, network_name
from app.services.loop_safe_locks import run_off_loop

logger = logging.getLogger(__name__)


async def save_on_named_account(state: Any, op: Any) -> dict:
    """A save to drafts on the account(s) the user named for it ("save this as a draft for
    my Bluesky account"; "for both accounts"); none named: the post's own."""
    return await save_on_named_accounts(state, [op])


async def save_on_named_accounts(state: Any, ops: Sequence[Any]) -> dict:
    """One post saved for the accounts its ops name ("as a draft for @a and @b", "for both
    accounts"): one draft on all of them (one save per account re-pointed the one draft,
    which ended on the last while the reply named all). A question or failure on any: nothing
    saved — a question keeps the accounts the others named, so its answer ("the second one")
    adds to them (:data:`turn_quotes.PENDING_SAVE_ACCOUNTS_KEY`), never drops them."""
    from app.agents.shared.turn_quotes import PENDING_SAVE_ACCOUNTS_KEY

    accounts: list[dict] = []
    ask: Optional[dict] = None
    for op in ops:
        # In a thread: a named network's one account is read from the database.
        found, stop = await run_off_loop(_op_save_accounts, state, op)
        if stop and not stop.get("ask"):
            return stop
        ask = ask or stop
        accounts += [a for a in found if a["id"] not in {b["id"] for b in accounts}]
    post_id = str(getattr(ops[0], "post_id", "") or "")
    if ask:
        state[PENDING_SAVE_ACCOUNTS_KEY] = {"post_id": post_id, "accounts": accounts}
        return ask
    return await _save_on(state, ops[0], _with_asked(state, post_id, accounts) if accounts else [])


def _with_asked(state: Any, post_id: str, accounts: list[dict]) -> list[dict]:
    """``accounts`` after the ones the asked turn's save of the same post already named (
    "for X and Threads" → "which Threads account?" → "the second one" kept X)."""
    from app.agents.shared.turn_quotes import ASKED_SAVE_ACCOUNTS_KEY

    asked = state.get(ASKED_SAVE_ACCOUNTS_KEY)
    if not isinstance(asked, Mapping) or str(asked.get("post_id") or "") != post_id:
        return accounts
    kept = [a for a in asked.get("accounts") or [] if isinstance(a, Mapping) and a.get("id")]
    out: list[dict] = []
    for account in [*kept, *accounts]:
        if account["id"] not in {a["id"] for a in out}:
            out.append(dict(account))
    return out


def _op_save_accounts(state: Any, op: Any) -> tuple[list[dict], Optional[dict]]:
    """The accounts one save op names: every account ("for both accounts", :func:`every_account_pick`)
    or the one :func:`named_save_account` finds; with the result to return instead when it asks or fails."""
    every = every_account_pick(
        state, getattr(op, "every_account", False), getattr(op, "accounts_quote", ""), getattr(op, "network", None),
        getattr(op, "network_quote", ""), getattr(op, "account_count", None), own=_post_accounts(state, op))
    if every is not None:
        accounts, ask = every
        if ask:
            from app.agents.shared.turn_quotes import remember_asked_request

            remember_asked_request(state)  # the answer ("X and Bluesky") may quote the request
            listed = ", ".join(map(_handle, ask["handles"]))
            return [], {"success": False, "ask": True, "accounts": listed, "error": f"you have "
                        f"{len(ask['handles'])} accounts ({listed}) — say which ones the draft is for."}
        return accounts, None
    from app.agents.graph.pipeline.save_accounts import any_account_pick

    if (some := any_account_pick(state, op)) is not None:  # "on one of my accounts"
        return some
    other = _picked_account(state, getattr(op, "account", ""), None)
    if other is not None and getattr(op, "network", None) and \
            canonical_platform(other.get("platform")) != canonical_platform(op.network):
        # One op naming a network AND an account on another ("X and @work.threads"): both accounts.
        account, stop = named_save_account(state, op.model_copy(update={"account": ""}))
        handle = {"id": other["id"], "network": canonical_platform(other.get("platform")),
                  "username": other.get("username")}
        return ([account] if account else []) + [handle], stop
    account, stop = named_save_account(state, op)
    return ([account] if account else []), stop


def _post_accounts(state: Any, op: Any) -> list[str]:
    """The accounts the op's board post is on now: its main one, then its targeted versions."""
    post = next((p for p in state.get("posts") or [] if isinstance(p, dict)
                 and str(p.get("id")) == str(getattr(op, "post_id", "") or "")), None) or {}
    own = [str(post.get("social_connection_id") or "")]
    own += [str(cid) for cid, e in (post.get("per_connection_settings") or {}).items()
            if isinstance(e, dict) and e.get("target") is True]
    return [cid for cid in dict.fromkeys(own) if cid]


def every_account_pick(state: Any, every: Any, quote: Any, network: Any = None, network_quote: Any = "",
                       count: Any = None, own: Sequence[str] = (), ids: Sequence[str] = (), chat_ok: bool = False,
                       ) -> Optional[tuple[list[dict], dict]]:
    """The accounts "both accounts", "all my accounts", "every account" stand for: the
    user's connected accounts — on the network they name, when they name one ("both my Threads
    accounts"). ``every`` is the planner's read and stands only when ``quote`` is the user's words, this
    turn's or the asked turn's — a schedule op's (``chat_ok``) an earlier message of the chat too.
    ``count``, the number of accounts the words fix ("both" = 2),
    smaller than the accounts there: ``([], {"network", "every", "handles"})`` — which ones, never a pick
    made for them. Else ``(accounts, {})``, ``own`` (the post's) first. None when it does not apply. No
    network named, the planner's ``ids`` all on one network the user has several accounts on name it
    (the schedule planner's "both my Threads accounts" as its Threads ids)."""
    from app.agents.shared.turn_quotes import quoted_this_turn

    if not every or not quoted_this_turn(state, quote, brief_ok=True, asked_ok=True, chat_ok=chat_ok):
        return None
    net = canonical_platform(network or None)
    if net and not quoted_this_turn(state, network_quote, brief_ok=True, asked_ok=True, chat_ok=chat_ok):
        net = None
    every_one = [{"id": str(a.get("id")), "network": canonical_platform(a.get("platform")),
                  "username": a.get("username")} for a in connected_accounts(state) if a.get("id")]
    nets = {a["network"] for a in every_one if a["id"] in {str(i) for i in ids}}
    if not net and len(nets) == 1 and sum(a["network"] in nets for a in every_one) > 1:
        net = next(iter(nets))
    accounts = [a for a in every_one if not net or a["network"] == net]
    if not accounts:
        return None  # nothing connected there: the usual path says so
    if isinstance(count, int) and 0 < count < len(accounts):
        handles = [str(a.get("username") or "") if net else
                   f"{a.get('username') or ''} ({network_name(a['network'])})".strip() for a in accounts]
        return [], {"network": net or "", "every": True, "handles": handles}
    rank = {cid: i for i, cid in enumerate(own)}
    return sorted(accounts, key=lambda a: rank.get(a["id"], len(rank))), {}


async def _save_on(state: Any, op: Any, accounts: list[dict]) -> dict:
    """The op's post (or text) saved on ``accounts`` — the first its main, the rest its
    targets; none: on the post's own accounts. The reply's note and ``saved_on`` are the
    accounts the saved draft is on, each named, or why it is on none."""
    from app.agents.graph.pipeline.save_accounts import saved_where
    from app.agents.tools.post_core_manage import save_to_drafts_core

    post_id, content = getattr(op, "post_id", "") or None, getattr(op, "content", "") or None
    if not accounts:
        result = await save_to_drafts_core(state, post_id=post_id, content=content)
    elif len(accounts) == 1:
        result = await save_to_drafts_core(state, post_id=post_id, content=content, connection_id=accounts[0]["id"])
    else:
        result = await save_to_drafts_core(state, post_id=post_id, content=content,
                                           connection_ids=[a["id"] for a in accounts])
    if not result.get("success"):
        return result
    note = ""
    if "connection_ids" in result:
        post = next((p for p in state.get("posts") or [] if isinstance(p, dict) and str(p.get("id")) == post_id), None)
        # In a thread: a free X account's tier is read from the database.
        line, result["saved_on"] = await run_off_loop(saved_where, state, post, result["connection_ids"])
        # Named when the user asked for accounts, or on none; a plain save on its own stays as it was.
        if accounts or getattr(op, "any_account", False) or not result["connection_ids"]:
            note = line
    if not note and accounts:
        named = [f"your {network_name(a['network'])} account {_handle(a.get('username'), a['network'])}".rstrip() for a in accounts]
        note = f"It is on {', '.join(named[:-1]) + ' and ' if len(named) > 1 else ''}{named[-1]}."
    if note:
        result["note"] = note
    return result


def named_save_account(state: Any, op: Any) -> tuple[Optional[dict], Optional[dict]]:
    """The account a save op names: ``({"id", "network", "username"}, None)``; ``(None, result)``
    when it must ask or fail; ``(None, None)`` when it names none. The network is the manage
    planner's field, kept when its quote is this turn's words; the account by
    :func:`account_pick` — one there: it; several: which one; none: connect one on Channels.
    Never a silent draft on no account or the chat's in place of a named one."""
    from app.agents.shared.turn_quotes import quoted_this_turn

    network = canonical_platform(getattr(op, "network", None))
    # The network's words this turn's, or the asked turn's ("which one?" → "the second one").
    if network and not quoted_this_turn(state, getattr(op, "network_quote", ""), brief_ok=True, asked_ok=True):
        network = None
    picked = _picked_account(state, getattr(op, "account", ""), network)
    if picked is not None:  # the one account they picked (f): never asked again
        return {"id": picked["id"], "network": canonical_platform(picked.get("platform")),
                "username": picked.get("username")}, None
    if str(getattr(op, "account", "") or "").strip():
        # An account that is no id of theirs (on the network named): asked, never a draft on another.
        return None, unknown_account(state, getattr(op, "account", ""), network)
    if not network:
        return None, None
    name = network_name(network)
    pick = account_pick(state, network)
    if pick is None and canonical_platform(state.get("social_connection_platform")) == network:
        pick = {"status": MAIN, "id": state.get("social_connection_id"),
                "username": state.get("social_connection_username")}
    if pick is None:
        return None, None
    if pick["status"] == SEVERAL:
        from app.agents.shared.turn_quotes import remember_asked_request

        remember_asked_request(state)  # the answer ("the second one") may name the network's words
        handles = ", ".join(h for h in (_handle(x, pick.get("platform")) for x in pick.get("handles") or []) if h)
        return None, {"success": False, "ask": True, "accounts": handles,
                      "error": f"you have {len(pick.get('handles') or [])} {name} "
                      f"accounts ({handles}) — say which one the draft is for."}
    if pick["status"] == NONE or not pick.get("id"):
        return None, {"success": False, "error": f"you have no {name} account connected — connect one on the "
                      "Channels page, then ask me again."}
    if pick["status"] == MAIN and not pick.get("username"):
        pick["username"] = state.get("social_connection_username")
    return {"id": pick["id"], "network": network, "username": pick.get("username")}, None


def _picked_account(state: Any, account_id: Any, network: Optional[str]) -> Optional[dict]:
    """The connected account whose id the manage planner picked (``account``: named, or chosen from the
    accounts the last reply listed — the model's read off ACCOUNTS), on ``network`` when one is named;
    None for anything that is no id of theirs. No handle or network word is read."""
    wanted = str(account_id or "").strip()
    if not wanted:
        return None
    return next((a for a in connected_accounts(state) if str(a.get("id") or "") == wanted
                 and (not network or canonical_platform(a.get("platform")) == network)), None)


def unknown_account(state: Any, account: Any, network: Optional[str] = None) -> dict:
    """A save's refusal of an ``account`` that is no id of the user's (on ``network``): which account, their
    accounts there listed by handle for the user (the planner reads them by id next turn, ACCOUNTS)."""
    from app.agents.shared.turn_quotes import remember_asked_request

    logger.info("[GRAPH:manage] unknown_account %r on %s", str(account)[:80], network)
    pool = [a for a in connected_accounts(state) if not network or canonical_platform(a.get("platform")) == network]
    if not pool:
        return {"success": False, "error": f"you have no {network_name(network)} account connected — connect one "
                "on the Channels page, then ask me again." if network else "you have no account connected — "
                "connect one on the Channels page, then ask me again."}
    remember_asked_request(state)  # the answer ("the second one") picks from these
    handles = ", ".join(map(account_name, pool))
    return {"success": False, "ask": True, "accounts": handles,
            "error": f"I couldn't tell which account you mean — you have {handles}; say which one the draft is for."}


def account_lines(state: Any) -> str:
    """The manage and create planners' ACCOUNTS block: every connected account by its id, so the one the user names
    or picks ("the second one") is copied as that id (f); "" when none is known."""
    accounts = connected_accounts(state)
    if not accounts:
        return ""
    rows = "\n".join(f"- {account_row(a)}" for a in accounts)
    return f"ACCOUNTS (the user's connected accounts, id: network @handle — name one by its id):\n{rows}\n\n"


def account_row(account: Mapping) -> str:
    """One account as a planner reads it: "<id>: X @me"."""
    return f"{account.get('id')}: {account_name(account)}"


def account_name(account: Mapping) -> str:
    """One account as the user reads it: "X @me", "LinkedIn Jane Doe"."""
    platform = account.get("platform")
    return f"{network_name(platform)} {_handle(account.get('username'), platform)}".rstrip()


def which_account(state: Any, ids: Sequence[str], quote: str, post: Optional[Mapping] = None,
                  every: bool = False) -> dict:
    """The op's "which one?" (:func:`pick_accounts`): ``{"network", "handles"}``, {} when none."""
    return pick_accounts(state, ids, quote, post, every)[1]


def pick_accounts(state: Any, ids: Sequence[str], quote: str, post: Optional[Mapping] = None,
                  every: bool = False, own: Optional[str] = None) -> tuple[list[str], dict]:
    """The accounts the schedule planner's ``ids`` stand for, and the question when it must ask:
    ``(ids, {"network", "handles"})`` ("schedule it on Threads" went to one of two Threads
    accounts the planner chose, or both). The ids stand when they are the user's pick
    (:func:`_users_pick`) or on a network where the user has one account. Else, per network, the chat's
    one account there takes it (a chat holding Threads @alpha scheduled to both Threads
    accounts) — or ``own``, a calendar entry's account, when it is on that network — and with several
    in scope (the chat's there, else all) it asks which. No ids and a
    ``post`` on no account: the network it was written for (``content_platform``) is the one."""
    from app.services.studio_plan import state_connection_ids

    ids = [str(i) for i in ids or [] if i]
    accounts, chat = connected_accounts(state), set(state_connection_ids(state))
    users = _users_pick(state, ids, quote, every, accounts)
    if not ids and post and (written := canonical_platform(post.get("content_platform"))):
        ids = [str(a.get("id")) for a in accounts if canonical_platform(a.get("platform")) == written]
    network_of = {str(a.get("id")): canonical_platform(a.get("platform")) for a in accounts}
    chosen: dict[Any, list[str]] = {}
    for network in dict.fromkeys(network_of[i] for i in ids if i in network_of):
        on = [a for a in accounts if canonical_platform(a.get("platform")) == network]
        if users or len(on) <= 1:
            continue
        if own and own in {str(a.get("id")) for a in on}:  # the calendar entry's own account there
            chosen[network] = [own]
            continue
        scope = [a for a in on if a.get("id") in chat] or on
        if len(scope) > 1:
            return [], {"network": network, "handles": [str(a.get("username") or "") for a in scope]}
        chosen[network] = [str(scope[0].get("id"))]
    picked = [j for i in ids for j in chosen.get(network_of.get(i), [i])]
    return list(dict.fromkeys(picked)), {}


def _users_pick(state: Any, ids: list[str], quote: str, every: bool, accounts: list) -> bool:
    """Whether ``ids`` are the user's own pick, not the planner's: the accounts a card's version-tab
    click carries; or, with ``accounts_quote`` the user's words in this chat (this turn's, the asked
    turn's or an earlier message's), each picked account's handle in it where the user has
    several on its network, ``every`` (the planner's "both / all my … accounts") with the ids covering
    each of those networks; or, the quote this turn's (or the asked turn's) alone, an answer to the
    account question the last turn asked ("the second one", ``turn_quotes.ASKED_ACCOUNT_KEY``); or, the
    quote failing, each such handle whole in this turn's (or the asked turn's) words. Never a
    word list: the quote is only checked to be the user's and to hold the handles."""
    from app.agents.shared.constants import TURN_CONNECTION_IDS_KEY
    from app.agents.shared.turn_quotes import (
        AGENT_READ, ASKED_ACCOUNT_KEY, holds_handle, quoted_this_turn, said_handle,
    )

    clicked = {str(i) for i in state.get(TURN_CONNECTION_IDS_KEY) or [] if i}  # a card's version-tab click
    if ids and set(ids) <= clicked:
        return True
    if not ids:
        return False
    if quote == AGENT_READ:  # the chat agent named these accounts by id
        return True

    def on(account: Mapping) -> set[str]:
        network = canonical_platform(account.get("platform"))
        return {str(a.get("id")) for a in accounts if canonical_platform(a.get("platform")) == network}

    picked = [a for a in accounts if str(a.get("id")) in ids]
    several = [a for a in picked if len(on(a)) > 1]
    if quote:
        this_turn = quoted_this_turn(state, quote, asked_ok=True)
        if this_turn and state.get(ASKED_ACCOUNT_KEY):
            return True
        if this_turn or quoted_this_turn(state, quote, asked_ok=True, chat_ok=True):
            if picked and all(holds_handle(quote, a.get("username")) for a in several):
                return True
            if every and several and all(on(a) <= set(ids) for a in several):
                return True
    # The quote mis-copied or missing ("@janet_roe" for the "@janetroe" typed): the
    # planner's ids still stand when each one's handle, where the user has several there, is in the
    # user's own words this turn (or the asked turn's) — the same whole-handle check, never a widening.
    return bool(several) and all(said_handle(state, a.get("username")) for a in several)


def which_account_line(params: Mapping, uk: bool) -> str:
    """The reply's question for :func:`which_account` (fixed in both languages); no handles: none
    connected on that network (:func:`op_ask`)."""
    handles = ", ".join(h for h in map(_handle, params.get("handles") or []) if h)
    n, name = len(params.get("handles") or []), network_name(params.get("network"))
    if params.get("every") and n:  # "both accounts" with more than two: which ones
        uk_word = "акаунти" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "акаунтів"
        mine = f"{name} " if params.get("network") else ""
        return (f"У вас {n} {uk_word} {mine}({handles}) — скажіть, у які з них його надіслати." if uk
                else f"You have {n} {mine}accounts ({handles}) — say which ones it goes to.")
    if not n:
        return (f"У вас немає підключеного акаунта {name} — підключіть його на сторінці «Канали» і попросіть "
                "мене ще раз." if uk else f"You have no {name} account connected — connect one on the Channels "
                "page, then ask me again.")
    if uk:
        word = "акаунти" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "акаунтів"
        return f"У вас {n} {word} {name} ({handles}) — скажіть, у який із них його надіслати."
    return f"You have {n} {name} accounts ({handles}) — say which one it goes to."



def resolve_accounts(state: Any, op: ScheduleOp, session_post: Optional[dict] = None,
                     item: Optional[dict] = None) -> list[str]:
    """The accounts an op acts on: those it names (``nameable_accounts``), else the post's own — the
    card's accounts (``post_limits.card_account_ids``, its account — none on a Studio post:
    the chat's main one — plus its targeted versions); a calendar draft
    of a board card, that card's. A card on no account (``studio_drafts.ACCOUNTS_CLEARED_KEY``: taken off
    every one, or several on its network) has none: ``[]``, the op asks (``needs_account``)."""
    from app.agents.tools.post_limits import card_account_ids
    from app.services.studio_plan import state_connection_ids

    if (every := _every(state, op)) is not None:  # "on both accounts": all of them, or ask which
        return [a["id"] for a in every[0]]
    chat = state_connection_ids(state)
    named = [cid for cid in op.connection_ids if cid in nameable_accounts(state)]
    if named:  # the planner's guess narrows to the chat's (or calendar entry's) one; else [] asks which
        own = str(item.get("connection_id") or "") if item is not None else None
        picked, ask = pick_accounts(state, named, op.accounts_quote, every=op.every_account, own=own or None)
        return [] if ask else picked
    if item is not None and item.get("connection_id"):  # a calendar post's every account (studio_plan.by_post)
        return _on_network(state, op, [str(c) for c in item.get("connection_ids") or [item["connection_id"]]])
    session_post = session_post or next((p for p in state.get("posts") or [] if isinstance(p, dict) and item
                                         and str(p.get("saved_draft_id") or "") == str(item.get("post_id"))), None)
    # The card's accounts: the one answer edits read too (``post_accounts.post_accounts``).
    own = card_account_ids(state, session_post) if session_post else chat[:1]
    return _on_network(state, op, own)


def _every(state: Any, op: ScheduleOp) -> Optional[tuple[list[dict], dict]]:
    """A schedule op's :func:`every_account_pick`."""
    return every_account_pick(state, op.every_account, op.accounts_quote, op.network, op.network_quote,
                              op.account_count, ids=op.connection_ids, chat_ok=True)


def op_network(state: Any, op: ScheduleOp) -> Optional[str]:
    """The network an op with no ids names (``ScheduleOp.network``), its quote the user's words in
    this chat — this turn's, the asked turn's, or an earlier message's; None otherwise."""
    from app.agents.shared.turn_quotes import quoted_this_turn

    network = canonical_platform(op.network or None)
    if op.connection_ids or not network or not quoted_this_turn(state, op.network_quote, asked_ok=True,
                                                                 chat_ok=True):
        return None
    return network


def _on_network(state: Any, op: ScheduleOp, own: list[str]) -> list[str]:
    """The target's own accounts, or — when the op names a network (:func:`op_network`) none of them
    is on — the user's account there as :func:`pick_accounts` takes it (the chat's one there, else
    their one connected there); several in scope or none connected: ``[]``, the op asks
    (:func:`op_ask`). Never the target's accounts on another network ("on Threads"
    scheduled an X calendar draft to X). Own accounts on it: those only."""
    network = op_network(state, op)
    if network is None:
        return own
    on = [str(a.get("id")) for a in connected_accounts(state) if canonical_platform(a.get("platform")) == network]
    if mine := [cid for cid in own if cid in on]:
        return mine
    picked, ask = pick_accounts(state, on, "") if on else ([], {})
    return [] if ask else picked


def op_ask(state: Any, op: ScheduleOp, post: Optional[Mapping] = None) -> dict:
    """The which-one question of an op left on no account: on the network it names with no ids
    (several there: their handles; none connected: no handles), else :func:`which_account`'s."""
    if (every := _every(state, op)) is not None:
        return every[1]
    network = op_network(state, op)
    if network is None:
        return which_account(state, op.connection_ids, op.accounts_quote, post, op.every_account)
    on = [str(a.get("id")) for a in connected_accounts(state) if canonical_platform(a.get("platform")) == network]
    return pick_accounts(state, on, "")[1] if on else {"network": network, "handles": []}


def nameable_accounts(state: Any) -> set[str]:
    """The accounts an op may name: the chat's, and the user's other connected ones —
    "schedule it on Threads" in a chat that holds only X goes to their Threads
    account, never to X."""
    from app.agents.shared.connected_accounts import connected_accounts
    from app.services.studio_plan import state_connection_ids

    return set(state_connection_ids(state)) | {a["id"] for a in connected_accounts(state)}


def named_accounts(state: Any, op: ScheduleOp) -> Optional[list[str]]:
    """The accounts ``op`` names, or None when it names none. ``[]`` when any of
    them is not the user's: an explicit choice is never widened — nor is a
    pick in this turn's words (``accounts_quote``: "on Threads @carol") the planner
    found no account for, to the post's own. Every account ("on both accounts"): them all,
    None when it must ask which (``resolve_accounts`` asks)."""
    if (every := _every(state, op)) is not None:
        return [a["id"] for a in every[0]] or None
    if not op.connection_ids:
        from app.agents.shared.turn_quotes import quoted_this_turn

        return [] if op.accounts_quote and quoted_this_turn(state, op.accounts_quote, asked_ok=True,
                                                            chat_ok=True) else None
    allowed = nameable_accounts(state)
    named = list(dict.fromkeys(str(cid) for cid in op.connection_ids))
    return named if all(cid in allowed for cid in named) else []


def delivery_accounts(state: Any, op: ScheduleOp) -> Optional[list[str]]:
    """The accounts an act on a post's existing deliveries (cancel, move, retry) narrows to: those
    :func:`named_accounts` names, else — the op naming only a network (:func:`op_network`) — every
    account the user has connected there ("cancel it on Bluesky" never cancels the X delivery);
    None when it names neither: every delivery. Never a "which one?": each delivery there is acted on."""
    named = named_accounts(state, op)
    if named is None and (network := op_network(state, op)) is not None:
        return [str(a.get("id")) for a in connected_accounts(state) if canonical_platform(a.get("platform")) == network]
    return named

__all__ = ["account_lines", "delivery_accounts", "every_account_pick", "nameable_accounts", "named_accounts", "op_ask",
           "op_network", "pick_accounts",
           "resolve_accounts",
           "save_on_named_account", "save_on_named_accounts", "which_account", "which_account_line"]
