"""A post asked for one network goes to the user's account on it.

"Write a post for Threads" in a chat whose main account is X was written for
Threads and then saved and scheduled to X: the post took the chat's main account,
whatever network the user named. The network is the planner's structured read
(``destination_platform``, validated by its quote: ``post_limits.set_turn_destination``),
never a word list over the message; this module only maps it to an
account, once per create turn (``planner.normalize_plan``):

* the chat's main account is on that network — the post stays on it, and the
  chat's accounts on other networks get no version of it (the user named one);
* else one of the chat's accounts is on it — the post goes to that account;
* else exactly one of the user's connected accounts is on it — that one;
* several connected there — the post is on no account and the reply asks which
  (pick it on the card, or name it when scheduling);
* none — the post is on no account and the reply says to connect one on Channels.

One post asked for several networks ("for X and Threads", the planner's
``also_destinations``, A4b) goes to each: the lead network's account takes the
post, each other network's account a version (:func:`several_networks`). "For each of
my channels" (``destination_all_networks``) names every connected network that
publishes, the same way (:func:`set_all_networks`).

Accounts the user named (:func:`requested_accounts`: the planner's connection ids, its
quote this turn's words) come first, per network, with or without other
networks: "on Threads @bob and X" — Threads @bob takes the post, X a version. A named
account that is none of their connected accounts there is ``UNKNOWN``: never another
account in its place — that network gets no post and the reply says why; when it could be
for more than one named network, the whole post is on no account. No handle or network
word picks an account: a value that is no id is planned once more
(:func:`account_feedback`), then asked; so is an account named with no words of the user's quoted.

Never silently another network: a post on no account is refused a schedule with
"which account?" (``op_accounts.resolve_accounts`` → ``needs_account``). A network
with no provider (Instagram, Facebook: written for, never published) or a paused
one maps to nothing and keeps the chat's accounts, as before.

The pick lives in ``post_limits.TURN_DESTINATION_ACCOUNT_KEY`` for the turn, with the
account's context: the writer reads its instructions, voice and posting language
(``post_limits.writing_state``, S1), the
char cap reads its platform (``post_limits.turn_account_platform``), the saved post
takes its id (:func:`apply_destination_account`), versions are limited to it
(:func:`version_accounts`) and the reply names it (:func:`destination_notes`).
"""

from __future__ import annotations

import logging
from typing import Any, Mapping, Optional, Sequence

from app.agents.generation_turn import field_of
from app.agents.shared.connected_accounts import connected_accounts, connected_known
from app.agents.shared.constants import TURN_INTENT_KEY
from app.agents.shared.networks import canonical_platform, network_name, provider_of
from app.agents.tools.post_limits import TURN_ALSO_KEY, TURN_DESTINATION_ACCOUNT_KEY, turn_destination

logger = logging.getLogger(__name__)

#: ``status`` of the pick.
MAIN, PICKED, SEVERAL, NONE, UNKNOWN = "main", "picked", "several", "none", "unknown"

#: This create's networks keep the order they were given in (a Set's: its first account is the primary), never
#: the chat's main account's first. Set for every create by ``agent_v2/adapters.run_create``.
IN_ORDER_KEY = "_turn_networks_in_order"

#: A board redo of posts on different accounts (:func:`keep_own_accounts`): one pick per writer, by the new
#: post's ``planned_ordinal``. Never the turn's one pick: the writers run in parallel.
OWN_PICKS_KEY = "_turn_own_account_picks"

Account = tuple[str, Optional[str], Mapping[str, Any]]


def _chat_accounts(state: Any) -> list[Account]:
    from app.agents.graph.pipeline.versions import chat_accounts

    return chat_accounts(state)


def resolve_destination_account(state: Any, redone: Sequence[str] = (), plan: Any = None) -> Optional[dict]:
    """Map this turn's destination network to an account (module docstring); the
    pick, kept in ``TURN_DESTINATION_ACCOUNT_KEY``, or None when nothing changes.
    With no network named, a redo of the posts ``redone`` keeps the accounts they
    are on (:func:`_kept_versions`, else :func:`kept_account`). Accounts the user named (:func:`requested_accounts`) win, per network."""
    state[TURN_DESTINATION_ACCOUNT_KEY] = None
    state[OWN_PICKS_KEY] = None
    destination = turn_destination(state)
    if field_of(state, "connection_ids"):
        # The caller's accounts are the chat's for this turn, whatever the words name; a create
        # naming some of their networks (``generation_rules`` keeps only those) goes to the accounts there.
        given = {canonical_platform(a[1]) for a in _chat_accounts(state)}
        if not destination or not {destination, *(state.get(TURN_ALSO_KEY) or [])} <= given:
            return None
    ids = {str(i) for i in redone or [] if i}
    targets = [p for p in state.get("posts") or [] if isinstance(p, Mapping) and str(p.get("id")) in ids]
    networks = [destination, *(state.get(TURN_ALSO_KEY) or [])] if destination else []
    named, unknown, left = requested_accounts(state, plan, networks)
    order = [None] if None in unknown else networks or list(dict.fromkeys([*named, *unknown]))
    if len(order) == 1 and order[0] in named:
        pick = _named_pick(state, named[order[0]])
        kept = _kept_accounts(state, targets, pick["platform"]) if targets else None
        if kept and {kept["id"], *(p["id"] for p in kept.get("also", ()))} == {a["id"] for a in named[order[0]]}:
            pick = kept  # a rewrite of posts already there: nothing moved, nothing to say
    elif named or unknown or len(networks) > 1:
        pick = several_networks(state, order, named, unknown)
    else:
        pick = account_pick(state, destination) if destination else (
            _kept_versions(state, targets) or kept_account(state, targets))
        if pick is not None and pick["status"] == SEVERAL:  # a redo of posts already on accounts there keeps them
            pick = _kept_accounts(state, targets, destination) or pick
    if pick is not None:
        if left:  # names none of theirs beside the accounts that took the post: said, nothing substituted
            pick = {**pick, "unmatched": left}
        state[TURN_DESTINATION_ACCOUNT_KEY] = pick
        logger.info("[GRAPH] destination account: %s %s", pick["platform"], pick["status"])
    return pick


def set_all_networks(state: Any, plan: Any) -> list[str]:
    """One post asked for every connected network ("for each of my channels"): the
    planner's ``destination_all_networks``, its quote this turn's words, becomes the
    turn's networks as if each were named ("for X, Threads and Bluesky", A4b) — the distinct networks
    of the user's connected accounts that publish (a provider, not paused), the chat's main account's
    first. Fewer than two, or the list unread: nothing changes (one post, as before). The networks set."""
    from app.agents.shared.turn_quotes import quoted_this_turn
    from app.agents.tools.post_limits import TURN_DESTINATION_KEY

    if not getattr(plan, "destination_all_networks", False) or not quoted_this_turn(
            state, getattr(plan, "destination_all_networks_quote", ""), brief_ok=True, asked_ok=True):
        return []
    accounts = connected_accounts(state)
    if not connected_known(state):
        return []  # the list could not be read: never a guess
    live = [n for n in dict.fromkeys(canonical_platform(a.get("platform")) for a in accounts)
            if n and (p := provider_of(n)) is not None and not p.paused]
    main = canonical_platform(state.get("social_connection_platform"))
    networks = sorted(live, key=lambda n: n != main)
    if len(networks) < 2:
        return []
    state[TURN_DESTINATION_KEY], state[TURN_ALSO_KEY] = networks[0], networks[1:]
    state[TURN_DESTINATION_ACCOUNT_KEY] = None
    return networks


def _accounts_quoted(state: Any, plan: Any) -> bool:
    """Whether the planner's ``destination_accounts_quote`` is the user's words: this turn's, the asked
    request's, or an earlier message of the chat this one continues."""
    from app.agents.shared.turn_quotes import quoted_this_turn

    quote = str(getattr(plan, "destination_accounts_quote", "") or "")
    return bool(plan is not None and quote and quoted_this_turn(state, quote, asked_ok=True, chat_ok=True))


def accounts_named(plan: Any) -> bool:
    """Whether the planner names an account of any kind for the new posts."""
    return bool(_plan_list(plan, "destination_accounts") or _plan_list(plan, "destination_unknown_accounts")
                or getattr(plan, "destination_every_account", False))


def accounts_unquoted(state: Any, plan: Any) -> bool:
    """The planner names an account its quote does not back: empty, or not the user's words. Never on a
    button's turn (Recreate), which holds no words of theirs to quote: those fields are not read there."""
    return accounts_named(plan) and not _accounts_quoted(state, plan) and not state.get(TURN_INTENT_KEY)


def _plan_list(plan: Any, field: str) -> list[str]:
    return list(dict.fromkeys(v for x in getattr(plan, field, None) or [] if (v := str(x or "").strip())))


def requested_accounts(state: Any, plan: Any, networks: Sequence[str]) -> tuple[dict, dict, list]:
    """The accounts this turn's message names for the new posts ("schedule it on Threads
    @anna", "on both my Threads accounts"): ``({network: accounts}, {network: names that are none of
    theirs})``. With ``destination_accounts_quote`` not the user's words (:func:`accounts_unquoted`, the one
    re-plan behind it) no id picks: each is "", a name still unknown, "every account" unread — the model
    named an account, so the post never falls back onto another. An account is read
    only as the id of one of theirs, on the named ``networks`` (any when none is
    named); "every account" takes the lead network's and each named one where the user has several. Names
    none of theirs: ``destination_unknown_accounts`` (said, picking nothing), an id of theirs on another
    network than named (by its name), and a value that is no id of theirs ("": which account was meant is
    asked). Such a name is unknown on the one named network left without a named account; with several such
    networks (which one it was for is unknown) or no network named and nothing matched, on ``None``: the
    whole post on no account. Nothing when the connected list could not be read: never a guess. Third: the
    missing names beside named accounts that took every network (the post stays on those; the reply says
    the rest)."""
    ids = _plan_list(plan, "destination_accounts")
    none_theirs = _plan_list(plan, "destination_unknown_accounts")
    quoted = _accounts_quoted(state, plan)
    every = quoted and bool(getattr(plan, "destination_every_account", False))
    if not (ids or none_theirs or every) or not (quoted or accounts_unquoted(state, plan)):
        return {}, {}, []
    accounts = connected_accounts(state)
    if not accounts and not connected_known(state):
        return {}, {}, []

    def on(network: Optional[str]) -> list[dict]:
        return [a for a in accounts if canonical_platform(a.get("platform")) == network]

    def live(network: Optional[str]) -> bool:
        provider = provider_of(network)
        return provider is not None and not provider.paused

    named: dict[str, list[dict]] = {}
    for network in networks if every else []:
        if live(network) and on(network) and (network == networks[0] or len(on(network)) > 1):
            named[network] = on(network)
    by_id = {str(a.get("id")): a for a in accounts if quoted}
    missing: list[str] = []
    for value in ids:
        account = by_id.get(value)
        if account is None:
            missing.append("")
        elif networks and canonical_platform(account.get("platform")) not in networks:
            missing.append(str(account.get("username") or ""))
    missing = list(dict.fromkeys([*missing, *(n.lstrip("@") for n in none_theirs)]))
    for network in networks or list(dict.fromkeys(canonical_platform(a.get("platform")) for a in accounts)):
        found = [a for a in on(network) if quoted and str(a.get("id")) in ids]
        if found and live(network):
            named[network] = [*named.get(network, []), *(a for a in found if a not in named.get(network, []))]
    free = [n for n in networks if n not in named]
    if not missing:
        return named, {}, []
    if (networks and not free) or (not networks and named):
        return named, {}, missing
    if len(free) == 1:  # the one named network left without its account: the name was for it
        return named, {free[0]: missing}, []
    return {}, {None: missing}, []  # no network, or several it could be for: never a guess — the post on none


def account_feedback(state: Any, plan: Any) -> str:
    """What the create planner is told when ``destination_accounts`` holds a value that is no id of the user's
    accounts, or an account off the networks it names, or when an account it names in any field is not backed
    by the user's words (:func:`accounts_unquoted`) — for its one retry (``planner.replan_accounts_once``);
    "" when it names none, every value is right, or the list is unread."""
    from app.agents.graph.pipeline.op_accounts import account_row

    unquoted = accounts_unquoted(state, plan)
    if not accounts_named(plan) or not (unquoted or _accounts_quoted(state, plan)):
        return ""
    ids = _plan_list(plan, "destination_accounts")
    accounts = {str(a.get("id")): a for a in connected_accounts(state) if a.get("id")}
    if not accounts and not connected_known(state):
        return ""
    first = canonical_platform(getattr(plan, "destination_platform", None))
    networks = [first, *(getattr(plan, "also_destinations", None) or [])] if first else []
    wrong = [repr(i) for i in ids if i not in accounts]
    off = [account_row(accounts[i]) for i in ids
           if i in accounts and networks and canonical_platform(accounts[i].get("platform")) not in networks]
    if not (wrong or off or unquoted):
        return ""
    faults = ([f"{', '.join(wrong)}: no id of theirs"] if wrong else []) + (
        [f"{'; '.join(off)}: not on the networks you named ({', '.join(networks)}) — the account on those, or the "
         "network added to also_destinations when the user asked for both"] if off else []) + (
        ["destination_accounts_quote is empty or not the user's words: give the User message's words naming those "
         "accounts, verbatim, or leave every account field empty (destination_every_account false) when the user "
         "named none"] if unquoted else [])
    return ("\n\nYOUR LAST PLAN NAMED AN ACCOUNT WRONG — " + "; ".join(faults) + ". Answer again with the same plan: "
            "destination_accounts holds only ids from ACCOUNTS; an account ACCOUNTS does not hold goes in "
            f"destination_unknown_accounts as written, its words quoted too. ACCOUNTS: {'; '.join(map(account_row, accounts.values()))}")


def _named_pick(state: Any, named: list[dict]) -> dict:
    """The pick for :func:`named_accounts`: the first takes the post, each other one rides as its
    version on the same network (``also``, as :func:`several_networks`'), so a schedule goes to each."""
    from app.agents.tools.post_limits import TURN_DESTINATION_KEY

    network = canonical_platform(named[0].get("platform"))
    chat = {a[0]: a[2] for a in _chat_accounts(state)}
    picks = []
    for account in named:
        context = dict(chat[account["id"]]) if account["id"] in chat else _load_context(state, account["id"])
        picks.append({"status": PICKED, "id": account["id"], "username": account.get("username"),
                      "platform": network, "text_limit": context.get("text_limit"), "context": context,
                      "chat_ids": [account["id"]]})
    state[TURN_DESTINATION_KEY] = network  # the writer writes for that network
    return {**picks[0], "also": picks[1:]} if len(picks) > 1 else picks[0]


def _kept_accounts(state: Any, targets: Sequence[Mapping], network: str) -> Optional[dict]:
    """A redo or details rewrite of posts already on accounts of ``network`` — each target's own account
    and its targeted versions (``op_accounts.resolve_accounts``' reading) — keeps those accounts: never
    "You have 2 Threads accounts… on no account yet" for a post scheduled on both. None when
    a target is on none there (truly no account: the several note stays)."""
    from app.agents.graph.pipeline.op_accounts import resolve_accounts
    from app.agents.graph.pipeline.schedule_schemas import ScheduleOp

    on = {str(a.get("id")): a for a in connected_accounts(state) if canonical_platform(a.get("platform")) == network}
    kept: list[str] = []
    for target in targets:
        own = resolve_accounts(state, ScheduleOp(action="schedule_next_slot"), session_post=dict(target))
        mine = [cid for cid in own if cid in on]
        if not mine:
            return None
        kept += [cid for cid in mine if cid not in kept]
    if not kept:
        return None
    return {**_named_pick(state, [on[cid] for cid in kept]), "kept": True}


def _kept_versions(state: Any, targets: Sequence[Mapping]) -> Optional[dict]:
    """A redo or Recreate that names no network, of posts on several accounts — each one's own and its
    targeted versions (``op_accounts.resolve_accounts``' reading) — keeps them all, as if the user had
    named them again: an X-only chat's post "for X and Threads", recreated, came back on X alone with no
    Threads version (8). The lead stays the post's own account. None when the targets are
    on one account, on different ones, or on exactly the chat's (its versions follow the chat, as before)."""
    from app.agents.graph.pipeline.op_accounts import resolve_accounts
    from app.agents.graph.pipeline.schedule_schemas import ScheduleOp
    from app.agents.tools.post_limits import TURN_DESTINATION_KEY
    from app.services.studio_plan import state_connection_ids

    targets = [t for t in targets if isinstance(t, Mapping)]
    if not targets:
        return None
    own = [resolve_accounts(state, ScheduleOp(action="schedule_next_slot"), session_post=dict(t)) for t in targets]
    kept = own[0]
    if len(kept) < 2 or any(o != kept for o in own[1:]) or set(kept) == set(state_connection_ids(state)):
        return None
    known = {str(a.get("id")): a for a in connected_accounts(state)}
    chat = {a[0]: a for a in _chat_accounts(state)}
    groups: dict[str, list[dict]] = {}
    for cid in kept:
        account = known.get(cid) or ({"id": cid, "platform": chat[cid][1], "username": chat[cid][2].get("username")}
                                     if cid in chat else None)
        network = canonical_platform((account or {}).get("platform"))
        if account is None or network is None:
            return None  # an account we cannot read: never a guess
        groups.setdefault(network, []).append(account)
    picks: list[dict] = []
    for on in groups.values():  # the lead's network first: its first account is the post's own
        first = _named_pick(state, on)
        picks += [{k: v for k, v in first.items() if k != "also"}, *first.get("also", [])]
    lead = picks[0]
    if lead["id"] == next(iter(state_connection_ids(state)), None):
        lead = {**lead, "status": MAIN}  # the chat's main account: its own caps and voice, as a create's (280 on free X)
    state[TURN_DESTINATION_KEY] = lead["platform"]  # the writer writes for the lead, as before
    return {**lead, "also": picks[1:], "kept": True}


def kept_account(state: Any, targets: Sequence[Mapping]) -> Optional[dict]:
    """A redo's pick (8): the account its posts are on when that is not the
    chat's main one — a Threads post an X chat wrote for Threads, redone ("Redo post
    1", Recreate), stays on Threads with its cap, instructions and voice, as if the
    user had named Threads again. Read from the posts' main account
    (``post_limits.post_account``: their own, else the one they were written for);
    every target on that one account, else None."""
    from app.agents.tools.post_limits import TURN_DESTINATION_KEY, main_account_id, post_account

    targets = [t for t in targets if isinstance(t, Mapping)]
    if not targets or len({main_account_id(state, t) for t in targets}) != 1:
        return None
    own = post_account(state, dict(targets[0]))
    platform = canonical_platform((own or {}).get("platform"))
    provider = provider_of(platform)
    if own is None or provider is None or provider.paused:
        return None
    chat = {a[0]: a[2] for a in _chat_accounts(state)}
    context = dict(chat[own["id"]]) if own["id"] in chat else _load_context(state, own["id"])
    username = context.get("username") or next(
        (a.get("username") for a in connected_accounts(state) if str(a.get("id")) == own["id"]), None)
    state[TURN_DESTINATION_KEY] = platform  # the writer writes for that network
    return {"status": PICKED, "id": own["id"], "username": username, "platform": platform,
            "text_limit": context.get("text_limit") or own.get("text_limit"), "context": context,
            "chat_ids": [own["id"]], "kept": True}


def keep_own_accounts(state: Any, targets: Sequence[Mapping]) -> None:
    """A redo that writes each of ``targets`` from its own post, after :func:`resolve_destination_account`: with no
    network or account named and no one pick for them all, posts on different accounts each keep their own — "for X,
    Threads and LinkedIn", one post each, recreated, all came back for the chat's default account, a saved LinkedIn
    draft moved to it too. Posts on the same accounts follow the chat, as before."""
    from app.agents.graph.pipeline.post_accounts import post_accounts

    if state.get(TURN_DESTINATION_ACCOUNT_KEY) or turn_destination(state) or field_of(state, "connection_ids"):
        return
    on = [[a[0] for a in post_accounts(state, dict(t), contexts=False)] for t in targets]
    if any(ids != on[0] for ids in on):
        state[OWN_PICKS_KEY] = [_own_pick(state, t) for t in targets]


def _own_pick(state: Any, target: Mapping) -> Optional[dict]:
    """The accounts ``target`` is on as a pick, its main one first; on none when the user took every account off it.
    None (the chat's, as before) when its main account is not one of theirs any more."""
    from app.agents.graph.pipeline.post_accounts import post_accounts
    from app.agents.tools.post_limits import for_no_account

    if for_no_account(dict(target)):
        return {"status": NONE, "id": None, "platform": canonical_platform(target.get("content_platform")),
                "chat_ids": [], "kept": True}
    chat = [a[0] for a in _chat_accounts(state)]
    theirs = {**{account_id: {} for account_id in chat}, **{str(a.get("id")): a for a in connected_accounts(state)}}
    accounts = post_accounts(state, dict(target))
    if not accounts or accounts[0][0] not in theirs or not accounts[0][1]:
        return None
    lead, *also = [{"status": MAIN if chat and account_id == chat[0] else PICKED, "id": account_id,
                    "username": context.get("username"), "platform": canonical_platform(platform),
                    "text_limit": context.get("text_limit") or theirs[account_id].get("text_limit"),
                    "context": dict(context), "chat_ids": [account_id]}
                   for account_id, platform, context in accounts if account_id in theirs and platform]
    return {**lead, "also": also, "kept": True}


def own_pick(state: Any, index: Any) -> Optional[dict]:
    """Writer ``index``'s own pick (:func:`keep_own_accounts`), None when the turn has one for all or none."""
    picks = state.get(OWN_PICKS_KEY) or []
    return picks[index] if isinstance(index, int) and 0 <= index < len(picks) else None


def own_state(state: Any, index: Any) -> Any:
    """``state`` (read-only) with writer ``index``'s own pick as the turn's destination; ``state`` with none."""
    from app.agents.tools.post_limits import TURN_DESTINATION_KEY, _WritingView

    pick = own_pick(state, index)
    return state if pick is None else _WritingView(state, {
        TURN_DESTINATION_ACCOUNT_KEY: pick, TURN_DESTINATION_KEY: pick["platform"], TURN_ALSO_KEY: []})


def several_networks(state: Any, networks: list, named: Optional[Mapping] = None,
                     unknown: Optional[Mapping] = None) -> Optional[dict]:
    """One post asked for several networks ("for X and Threads"): the
    post goes to the first network's account — the chat's main one's network
    first, else the first named that resolves to an account — and the others ride
    as its versions (``also``: one :func:`account_pick` each, so several or no
    accounts there is said for that network) — in a chat with no default too. A network with accounts the user
    named (``named``) takes those, one with a handle that is none of theirs
    (``unknown``) none (``UNKNOWN``). The writer writes for the lead."""
    from app.agents.tools.post_limits import TURN_DESTINATION_KEY

    named, unknown = named or {}, unknown or {}
    chat = _chat_accounts(state)
    # A chat with no default resolves every named network too (it took the first and dropped the rest).
    main = canonical_platform(chat[0][1]) if chat else None
    picks = []
    # Stable: the main account's network leads, unless the order is the user's own.
    for network in networks if state.get(IN_ORDER_KEY) else sorted(networks, key=lambda n: n != main):
        if network in named:  # the accounts the user named there: the first and its versions
            first = _named_pick(state, named[network])
            picks += [{k: v for k, v in first.items() if k != "also"}, *first.get("also", [])]
            continue
        if network in unknown:
            picks.append({"status": UNKNOWN, "id": None, "platform": network,
                          "handles": list(unknown[network]), "chat_ids": []})
            continue
        pick = account_pick(state, network)
        if pick is not None and pick["status"] == SEVERAL and len(networks) > 1:
            pick = preferred_account(state, network) or pick
        if pick is None and chat and network == main:  # every chat account is on it: the chat's main one
            pick = {"status": MAIN, "id": chat[0][0], "platform": network,
                    "chat_ids": [a[0] for a in chat if canonical_platform(a[1]) == network]}
        if pick is not None:
            picks.append(pick)
    if not picks:
        return None
    first = next((p for p in picks if p["status"] in (MAIN, PICKED)), picks[0])
    first = {**first, "also": [p for p in picks if p is not first]}
    if first["platform"]:  # a post on no network's account is still written for the network named
        state[TURN_DESTINATION_KEY] = first["platform"]
    return first


def preferred_account(state: Any, network: str) -> Optional[dict]:
    """One post for several networks ("for all my socials") on a network where the user has several
    accounts: their default account if it is there, else the one their latest scheduled post there went to, else
    the first — one ``PICKED`` pick naming the others (``passed``), so no network is left out silently. A post for
    that network alone keeps asking which (``SEVERAL``): a personal and a brand account are never picked between
    unasked."""
    connected = [a for a in connected_accounts(state) if canonical_platform(a.get("platform")) == network]
    if len(connected) < 2:
        return None
    chosen = usual_account(state.get("_user_id"), [str(a["id"]) for a in connected])
    account = next((a for a in connected if str(a["id"]) == chosen), connected[0])
    context = _load_context(state, account["id"])
    return {"status": PICKED, "id": account["id"], "username": account.get("username"), "platform": network,
            "text_limit": context.get("text_limit"), "context": context, "chat_ids": [account["id"]],
            "passed": [a.get("username") or "" for a in connected if a is not account]}


def usual_account(user_id: Any, ids: Sequence[str]) -> Optional[str]:
    """Of the user's accounts ``ids`` (one network's), their default one, else the one their latest scheduled post
    went to; None when neither (or the read fails)."""
    from uuid import UUID

    from sqlalchemy import select

    from app.database import SessionLocal
    from app.models.scheduled_post import ScheduledPost
    from app.models.user import User

    try:
        uid = UUID(str(user_id))
    except (TypeError, ValueError):
        return None
    db = SessionLocal()
    try:
        default = str(getattr(db.get(User, uid), "mcp_default_connection_id", None) or "")
        if default in ids:
            return default
        latest = db.execute(
            select(ScheduledPost.social_connection_id)
            .where(ScheduledPost.user_id == uid, ScheduledPost.social_connection_id.in_([UUID(i) for i in ids]))
            .order_by(ScheduledPost.scheduled_at.desc()).limit(1)).scalar()
        return str(latest) if latest else None
    except Exception:
        logger.exception("[GRAPH] usual account read failed")
        return None
    finally:
        db.close()


def account_pick(state: Any, destination: Optional[str]) -> Optional[dict]:
    """The user's account on ``destination`` by the module docstring's rules, or None
    when nothing changes (no network, none it publishes to, every chat account on it)."""
    provider = provider_of(destination)
    if not destination or provider is None or provider.paused:
        return None
    chat = _chat_accounts(state)
    on_network = [a for a in chat if canonical_platform(a[1]) == destination]
    if not chat and canonical_platform(state.get("social_connection_platform")) == destination:
        return None  # the main account's network, its id unknown: as before
    pick: Optional[dict]
    if chat and on_network and on_network[0][0] == chat[0][0]:
        if len(on_network) == len(chat):
            return None  # every account of the chat is on it: nothing to change
        pick = {"status": MAIN, "id": chat[0][0]}
    elif on_network:
        account_id, _platform, context = on_network[0]
        pick = {"status": PICKED, "id": account_id, "username": context.get("username"),
                "text_limit": context.get("text_limit"), "context": dict(context)}
    else:
        everyone = connected_accounts(state)
        if not connected_known(state):
            return None  # the list could not be read: never re-point a post on a guess
        connected = [a for a in everyone if canonical_platform(a.get("platform")) == destination]
        if len(connected) == 1:
            context = _load_context(state, connected[0]["id"])
            pick = {"status": PICKED, "id": connected[0]["id"], "username": connected[0].get("username"),
                    "text_limit": context.get("text_limit"), "context": context}
        elif connected:
            pick = {"status": SEVERAL, "id": None, "handles": [a.get("username") or "" for a in connected]}
        else:
            pick = {"status": NONE, "id": None}
    pick.update(platform=destination, chat_ids=[a[0] for a in on_network])
    if pick["status"] == PICKED and pick["id"] in pick["chat_ids"]:
        # The picked one first: it is the post's main account.
        pick["chat_ids"] = [pick["id"], *[i for i in pick["chat_ids"] if i != pick["id"]]]
    elif pick["status"] == PICKED:
        pick["chat_ids"] = [pick["id"]]
    return pick


def _load_context(state: Any, account_id: str) -> dict:
    """The account's block as a chat holds its accounts' (``sessions.accounts.account_context``:
    writer instructions, bio, voice, posting language, text limit), {} when unreadable."""
    from uuid import UUID

    from app.database import SessionLocal
    from app.models.social_connection import SocialConnection
    from app.models.user import User
    from app.services.sessions.accounts import account_context

    try:
        db = SessionLocal()
        try:
            user = db.get(User, UUID(str(state.get("_user_id"))))
            connection = db.get(SocialConnection, UUID(str(account_id)))
            if user is None or connection is None or connection.user_id != user.id:
                return {}
            return account_context(db, connection, user)
        finally:
            db.close()
    except Exception:
        logger.exception("[GRAPH] destination account context of %s unreadable", account_id)
        return {}


def _pick(state: Any) -> Optional[dict]:
    pick = state.get(TURN_DESTINATION_ACCOUNT_KEY)
    return pick if isinstance(pick, dict) and pick.get("status") else None


def apply_destination_account(state: Any, post_id: Optional[str]) -> None:
    """The staged new post (``_pending_post:<id>``) on the picked account, or on
    none (``ACCOUNTS_CLEARED_KEY``: a schedule asks which) when the user has none,
    or several, on the network; a board redo's on its own post's (:func:`own_pick`).
    The chat's main account needs no mark."""
    from app.services.studio_drafts import ACCOUNTS_CLEARED_KEY

    key = f"_pending_post:{post_id}"
    post = state.get(key) if post_id else None
    pick = own_pick(state, (post or {}).get("planned_ordinal")) or _pick(state)
    if pick is None or pick["status"] == MAIN or not isinstance(post, dict):
        return
    post = dict(post)
    if pick["id"]:
        post["social_connection_id"] = pick["id"]
        post.pop(ACCOUNTS_CLEARED_KEY, None)
    else:
        post["social_connection_id"] = None
        post[ACCOUNTS_CLEARED_KEY] = True
    state[key] = post


def version_accounts(state: Any, accounts: list[Account]) -> list[Account]:
    """The accounts a new post gets versions for: the chat's, or — with a picked
    destination — only those on that network (none when it is on no account; just
    the picked one, so no version, when the chat does not hold it)."""
    pick = _pick(state)
    if pick is None:
        return accounts
    by_id = {a[0]: a for a in accounts}
    chosen = [by_id[i] for i in pick.get("chat_ids") or [] if i in by_id]
    if not pick.get("also") or not pick.get("id"):
        return chosen  # several networks with the post on no account: no versions either
    chosen = chosen or [(pick["id"], pick["platform"], pick.get("context") or {})]
    for other in pick["also"]:  # "for X and Threads": each other network's accounts
        if other["status"] in (MAIN, PICKED):
            chosen += [by_id.get(i) or (i, other["platform"], other.get("context") or {})
                       for i in other.get("chat_ids") or [] if i not in {a[0] for a in chosen}]
    return chosen


def _handle(name: Optional[str], platform: Optional[str] = None) -> str:
    """"@me" on a network of handles, the name as it is on LinkedIn (``networks.account_handle``)."""
    from app.agents.shared.networks import account_handle

    return account_handle(platform, name)


def destination_notes(state: Any, created: int, scheduled: bool = False) -> list[str]:
    """The pick's line (English; finalize localizes it); ``scheduled``: placed this turn, no "when you schedule"."""
    pick = _pick(state)
    if pick is None or not created:
        return []
    left = [_unknown_line(state, {"handles": pick["unmatched"]})] if pick.get("unmatched") else []
    if pick.get("kept"):
        return left  # a redo that stays on its post's account: nothing moved, nothing to say
    return _pick_notes(state, pick, created, scheduled) + left


def _pick_notes(state: Any, pick: dict, created: int, scheduled: bool) -> list[str]:
    if pick.get("also"):
        return _several_notes(state, pick, created, scheduled)
    network = network_name(pick["platform"])
    it = "they go" if created > 1 else "it goes"
    them = "these posts" if created > 1 else "it"  # a subject: "so these posts are …", never "so them are"
    if pick["status"] == MAIN:
        return [f"Written for {network} only, as you asked — your other accounts in this chat got no version."]
    if pick["status"] == PICKED:
        handle = _handle(pick.get("username"), pick.get("platform"))
        account = f"your {network} account {handle}".strip()
        # The post owns that account: "Write for" stays as it is, nothing else moves.
        return [f"Written for {account}" + ("." if scheduled else f" — when you schedule, {it} there.")]
    if pick["status"] == UNKNOWN:
        return [_unknown_line(state, pick, "the posts are" if created > 1 else "the post is", "on no account yet")]
    if pick["status"] == SEVERAL:
        known = [h for h in (_handle(x, pick.get("platform")) for x in pick.get("handles") or []) if h]
        handles = ", ".join(dict.fromkeys(known))  # two accounts of one name: said once, and no name tells them apart
        if _schedule_planned(state):  # placement says the kept time and what to do
            return [f"You have {len(pick.get('handles') or [])} {network} accounts ({handles}), so {them} "
                    f"{'are' if created > 1 else 'is'} on no account yet."]
        if len(set(known)) < len(known):
            return [f"You have {len(known)} {network} accounts ({handles}), so {them} {'are' if created > 1 else 'is'} "
                    "on no account yet — pick one in Edit & Schedule on the post's card."]
        return [
            f"You have {len(pick.get('handles') or [])} {network} accounts ({handles}), so {them} "
            f"{'are' if created > 1 else 'is'} on no account yet — pick one in Edit & Schedule on the post's card, or "
            f'name it when you schedule ("schedule it on {_handle((pick.get("handles") or [""])[0], pick.get("platform"))} '
            'tomorrow at 9").'
        ]
    return [
        f"You have no {network} account connected, so {them} {'are' if created > 1 else 'is'} on no "
        f"account yet — connect one on the Channels page, then pick it in Edit & Schedule on the post's card."
    ]


def _schedule_planned(state: Any) -> bool:
    """This create turn's plan schedules its posts (``create_place`` places them next)."""
    from app.agents.graph.pipeline.create_place import PLAN_ACTIONS_KEY

    return bool((state.get(PLAN_ACTIONS_KEY) or {}).get("placement_schedule"))


def said_no_account(state: Any) -> bool:
    """This turn's destination note already says its posts are on no account (several,
    none, or a named handle none of theirs, on the network), so a placement's "This post
    has no account" repeats it (h)."""
    pick = _pick(state)
    return bool(pick and not pick.get("kept") and pick["status"] in (SEVERAL, NONE, UNKNOWN))


def _several_notes(state: Any, pick: dict, created: int, scheduled: bool = False) -> list[str]:
    """The reply's lines for one post on several networks: where it goes, and
    each named network it could not go to, with why."""
    them, are = ("these posts", "are") if created > 1 else ("it", "is")  # a subject, never "them are"
    going = [p for p in (pick, *pick["also"]) if p["status"] in (MAIN, PICKED) and p.get("id")]
    lines = []
    if going:
        known = {str(a.get("id")): a.get("username") for a in connected_accounts(state)}

        def place(p: dict) -> str:
            own = p.get("username") or (state.get("social_connection_username") if p["status"] == MAIN else None)
            # Every account of the network it goes to: two X accounts ticked in "Write for" are both named.
            names = list(dict.fromkeys(
                [own, *(known.get(str(i)) for i in p.get("chat_ids") or [] if str(i) != str(p.get("id")))]))
            handles = [h for h in (_handle(n, p["platform"]) for n in names if n) if h]
            listed = handles[0] if len(handles) == 1 else ", ".join(handles[:-1]) + " and " + handles[-1] if handles else ""
            return f"{network_name(p['platform'])} {listed}".strip()
        names = [place(p) for p in going]
        listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        lines.append(f"Written for {listed}" + ("." if scheduled else f" — when you schedule, "
                     f"{'they go' if created > 1 else 'it goes'} {'to each' if len(going) > 1 else 'there'}."))
        for p in going:  # a network with several accounts: the one taken, and how to add the others
            if p.get("passed"):
                others = ", ".join(h for h in (_handle(x, p["platform"]) for x in p["passed"]) if h)
                lines.append(f"On {network_name(p['platform'])} the post is for {_handle(p.get('username'), p['platform'])}"
                             f" (not published yet); you also have {others}: say \"also on {others.split(', ')[0]}\" to "
                             "add it.")
    # Every network with no account is one line (three networks were three near-identical paragraphs).
    missing = list(dict.fromkeys(network_name(p["platform"]) for p in (pick, *pick["also"]) if p["status"] == NONE))
    for p in (pick, *pick["also"]):
        network = network_name(p["platform"])
        if p["status"] == SEVERAL:
            handles = ", ".join(h for h in map(_handle, p.get("handles") or []) if h)
            lines.append(f"You have {len(p.get('handles') or [])} {network} accounts ({handles}), so {them} "
                         f"{are} not on {network} yet — pick the one you want in Edit & Schedule on the post's card.")
        elif p["status"] == NONE and missing:
            listed = missing[0] if len(missing) == 1 else ", ".join(missing[:-1]) + " or " + missing[-1]
            one, it = ("one", "it") if len(missing) == 1 else ("them", "each")
            lines.append(f"You have no {listed} account connected, so {them} {are} not on "
                         f"{listed.replace(' or ', ' and ')} — connect {one} on the Channels page, then pick {it} in "
                         "Edit & Schedule on the post's card.")
            missing = []
        elif p["status"] == UNKNOWN:
            lines.append(_unknown_line(state, p, "the posts are" if created > 1 else "the post is",
                                       f"not on {network}" if p["platform"] else "on no account yet"))
    return lines


def _unknown_line(state: Any, pick: Mapping, posts: str = "", outcome: str = "") -> str:
    """Names the user gave that the planner matched to no connected account of theirs on the network:
    said, with theirs to name instead, never another account in its place. Worded true whatever the name is, so
    nothing compares it with theirs; a value the planner gave that is no id ("") carries no
    name to say: which account was meant is asked."""
    from app.agents.graph.pipeline.op_accounts import account_name

    network = pick.get("platform")
    where = f"{network_name(network)} " if network else ""
    theirs = ", ".join(account_name(a) for a in connected_accounts(state)
                       if not network or canonical_platform(a.get("platform")) == network)
    asked = [_handle(name, network) for name in pick.get("handles") or [] if name]
    so = f", so {posts} {outcome}" if posts else ""
    if not asked:
        name = f" ({theirs})" if theirs else ""
        if not posts:
            return f"I couldn't tell which other of your {where}accounts you meant — name it{name}."
        return (f"I couldn't tell which of your {where}accounts you meant{so} — pick one in Edit & "
                f"Schedule on the post's card, or name it{name}.")
    named = asked[0] if len(asked) == 1 else ", ".join(asked[:-1]) + " and " + asked[-1]
    it = "it" if len(asked) == 1 else "them"
    name = f"name one of yours ({theirs}), or " if theirs else ""
    return (f"I couldn't match {named} to any of your connected {where}accounts{so} — {name}connect {it} on the "
            "Channels page.")


__all__ = [
    "account_pick",
    "said_no_account",
    "apply_destination_account",
    "destination_notes",
    "keep_own_accounts",
    "own_pick",
    "own_state",
    "resolve_destination_account",
    "set_all_networks",
    "several_networks",
    "version_accounts",
]
