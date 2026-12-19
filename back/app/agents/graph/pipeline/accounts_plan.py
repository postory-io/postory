"""What a ``set_accounts`` op leaves a board post on, read from the chat's state alone; nothing is written.

Split out of ``schedule_setup_ops``: the op itself (``SetupOps._setup_set_accounts``) and the check of a
thread that follows it in one chat v2 batch (``agent_v2.validate.check_thread``, :func:`post_after`) ask the same
:func:`accounts_plan`, so a thread's parts are measured on the accounts the op will really leave.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Optional

from app.agents.shared.networks import canonical_platform

#: Most accounts one post goes to: the one per-post cap of every surface (``MAX_DRAFT_ACCOUNTS``, the MCP/API
#: draft contract; the card PUT's ``target_connection_ids`` cap).
MAX_ACCOUNTS = 10
#: The op changes nothing: the post already goes to exactly these accounts.
UNCHANGED = "accounts_unchanged"


@dataclass(frozen=True)
class AccountsPlan:
    """``target``: the accounts the post goes to after the op (``current`` now, ``named`` by it). ``code``: "" when
    the op runs, :data:`UNCHANGED`, or its refusal (``params`` its reply's)."""

    current: list[str]
    target: list[str] = field(default_factory=list)
    named: list[str] = field(default_factory=list)
    code: str = ""
    params: dict[str, Any] = field(default_factory=dict)


def names_unknown(state: Any, op: Any) -> bool:
    """Whether the op names an account that is not the user's. A network named alone ("remove X" with two X accounts)
    is the network's, its accounts_quote a copy of the network's words: settled by :func:`accounts_plan` (D7), never
    "not your account"."""
    from app.agents.graph.pipeline.op_accounts import named_accounts, op_network

    by_network = not op.connection_ids and op_network(state, op) is not None
    return (named_accounts(state, op) == [] and not by_network) or any(names_unknown(state, o) for o in op.also)


def _names_post(op: Any) -> tuple:
    return (op.list, op.position, op.post_id, op.named_by, op.ref_date, op.ref_time, op.pick_quote)


def only_together(ops: Iterable[Any]) -> list[Any]:
    """A plan's ops, its neighbouring ``set_accounts`` "only" ops on one post as one (``ScheduleOp.also``): "only X and
    Bluesky" read as one op per network left the post on the last alone. The accounts are those of
    all of them; what one of them refuses or asks holds the post, nothing of it set."""
    out: list[Any] = []
    for op in ops:
        last = out[-1] if out else None
        if last is not None and all(o.action == "set_accounts" and o.accounts_mode == "only" for o in (last, op)) and \
                _names_post(last) == _names_post(op):
            out[-1] = last.model_copy(update={"also": [*last.also, op]})
            continue
        out.append(op)
    return out


def accounts_plan(state: Any, op: Any, entry: Mapping) -> AccountsPlan:
    """What ``set_accounts`` op does to the accounts of board post ``entry`` (module docstring)."""
    from app.agents.tools.post_limits import card_account_ids
    from app.services.studio_drafts import ACCOUNTS_CLEARED_KEY, ACCOUNTS_SET_KEY

    current = card_account_ids(state, entry)
    mode = op.accounts_mode or "add"
    named: list[str] = []
    for one in (op, *op.also):
        found, ask = _named(state, one, current, mode)
        if ask is not None:
            return AccountsPlan(current, code="needs_account", params={**ask, "held": 1})
        if not found and mode in ("only", "add", "remove", "all"):
            return AccountsPlan(current, code="accounts_unnamed")
        named += [a for a in found if a not in named]
    if mode == "add":
        target = current + [a for a in named if a not in current]
    elif mode == "remove":
        target = [c for c in current if c not in named]
    elif mode == "none":
        target = []
    else:  # only, all
        target = [c for c in current if c in named] + [a for a in named if a not in current]
    if len(target) > MAX_ACCOUNTS:
        return AccountsPlan(current, target, named, "too_many_accounts", {"max": MAX_ACCOUNTS, "count": len(target)})
    notes = {"absent": [a for a in named if a not in current]} if mode == "remove" else \
        {"present": [a for a in named if a in current]} if mode == "add" else {}
    marked = entry.get(ACCOUNTS_CLEARED_KEY) if not target else entry.get(ACCOUNTS_SET_KEY)
    code = UNCHANGED if set(target) == set(current) and marked else ""
    return AccountsPlan(current, target, named, code, notes)


def post_after(state: Any, ops: Iterable[Any], post: dict) -> dict:
    """``post`` as one action's ``set_accounts`` ops leave it, in order: the card's own tick
    (``card_edit.tick_accounts``) on a copy. An op that is refused changes nothing and holds the post's later ones
    (``SetupOps.held_by_setup``)."""
    from app.services.sessions.card_edit import tick_accounts

    for op in only_together(ops):
        if names_unknown(state, op):
            break
        plan = accounts_plan(state, op, post)
        if plan.code and plan.code != UNCHANGED:
            break
        if not plan.code:
            post = dict(post)
            tick_accounts(post, plan.target, main_id=state.get("social_connection_id"))
    return post


def account_networks(state: Any) -> dict[str, Optional[str]]:
    """``{account id: network}`` of the user's connected accounts."""
    from app.agents.shared.connected_accounts import connected_accounts

    return {str(a.get("id")): canonical_platform(a.get("platform")) for a in connected_accounts(state)}


def _settle(state: Any, op: Any, ids: list[str], current: list[str], mode: str) -> tuple[list[str], Optional[dict]]:
    """``ids`` per network as D7 takes them: the user's own pick, or a network where they have one
    account, stands; else the post's own accounts there settle it; else ``pick_accounts`` (the
    chat's one there) or its question. A removal takes the post's accounts on the network."""
    from app.agents.graph.pipeline.op_accounts import _users_pick, pick_accounts
    from app.agents.shared.connected_accounts import connected_accounts

    accounts, net_of = connected_accounts(state), account_networks(state)
    out: list[str] = []
    for network in dict.fromkeys(net_of.get(i) for i in ids):
        mine = [i for i in ids if net_of.get(i) == network]
        on = [cid for cid, net in net_of.items() if net == network]
        if network is None or len(on) <= 1 or _users_pick(state, mine, op.accounts_quote, op.every_account, accounts):
            out += mine
            continue
        post_on = [c for c in current if c in on]
        if post_on:
            out += post_on
            continue
        if mode == "remove":
            out += mine  # not on the post: nothing to take off (named as absent)
            continue
        picked, ask = pick_accounts(state, mine, op.accounts_quote)
        if ask:
            return [], ask
        out += picked
    return list(dict.fromkeys(out)), None


def _named(state: Any, op: Any, current: list[str], mode: str) -> tuple[list[str], Optional[dict]]:
    """The accounts the op names, or the question to ask instead."""
    from app.agents.graph.pipeline.op_accounts import every_account_pick, op_network

    every = every_account_pick(state, op.every_account, op.accounts_quote, op.network, op.network_quote,
                               op.account_count, own=current, ids=op.connection_ids, chat_ok=True)
    if every is not None:
        accounts, ask = every
        return ([], ask) if ask else ([a["id"] for a in accounts], None)
    net_of = account_networks(state)
    network = op_network(state, op)
    if mode == "all":
        return [cid for cid, net in net_of.items() if not network or net == network], None
    if op.connection_ids:
        return _settle(state, op, list(dict.fromkeys(str(c) for c in op.connection_ids)), current, mode)
    if network:
        on = [cid for cid, net in net_of.items() if net == network]
        if not on:
            return [], {"network": network, "handles": []}  # none connected there: how to connect one
        return _settle(state, op, on, current, mode)
    return [], None


__all__ = ["MAX_ACCOUNTS", "UNCHANGED", "AccountsPlan", "account_networks", "accounts_plan", "names_unknown",
           "only_together", "post_after"]
