"""The chat agent's changes that run only on the user's click.

Text from outside the user (``shared.outside_text``: a page, a search, a stranger's reply, a document, a connector's
answer, a page shared from Chrome) can carry words written to steer the agent. So an action whose effect leaves the
chat does not run on the model's word in a turn that took such text in:

* :data:`TURN_GATED` — a post sent at a time (a schedule op but ``cancel``, a ``duplicate`` with a time, a repeat,
  a create's own placing ``place``) or published now: held when THIS turn took outside text in. With none, scheduling on the user's
  word runs as asked, no click (the product's design).
* :data:`CHAT_GATED` — a sent post changed, instructions, a skill or an Elements text that ride every later chat, a
  no-login link to a post, an Auto-plug, a feed, a renewal, a message to the team: held once THIS CHAT took outside
  text in, in any turn (its text stays in the chat's history). Rare asks; a click costs little there. An account's
  finisher written or turned on too (``posting_times``): its text goes out after every later thread.
* ``share`` op ``chat`` — the whole chat made public: always held (its quote gate only proves a span of the message
  was copied).

``apply_tool`` names the held actions (:func:`held_numbers`); the ``executor`` runs the rest, says each held one
waits (:data:`CLICK_LINE`) and logs one card for them (:func:`hold`): the connector approval card's own
(``connector_approval``: the actions and their fields, Approve and Deny; no "Always allow"). Its Approve is a turn
of its own (:func:`answer_click`): exactly the held actions, refs pinned to the posts they named, run once by the
executor with no model; Deny or a spent or expired card runs nothing. In a turn an AI app or the API started no
one could click: nothing is held there (those callers are apps the user approved).
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from google.adk.events import Event

logger = logging.getLogger(__name__)

#: ``{offer_id: {"actions": [dict], "status": "pending"|"done"|"denied", "expires_at": iso}}``, newest last.
HELD_KEY = "_v2_held_actions"
MAX_HELD = 10
#: How long a held card can be approved (a connector's pending call's hour).
HELD_FOR = timedelta(hours=1)
#: The click turn's route: straight to the executor, no model.
HELD_ROUTE = "HELD_RUN"
#: The card's connector name: the changes are Postory's own.
POSTORY = "Postory"

# No reason given: a whole chat made public waits with no outside text read.
CLICK_LINE = "This waits for you: it runs only when you press Approve on the card below."
DENIED_LINE = "Not done: nothing was changed."
SPENT_LINE = "Not done: that card was already used or has expired. Ask me again."
#: A held action on one post whose ``$N`` made several (a create that redid two): never the first one taken.
SEVERAL_LINE = "I didn't do one step: it takes one post, and several were made. Tell me its number and ask me again."

#: Ops of a kind that are held; ``None``: every op.
TURN_GATED: dict[str, Optional[frozenset]] = {
    "schedule": frozenset({"schedule", "next_slot", "move", "retry", "set_accounts", "set_settings",
                           "use_shared_text", "fix_issues", "duplicate"}),
    "publish": None,
    "repeat": None,
}
CHAT_GATED: dict[str, Optional[frozenset]] = {
    "manage": frozenset({"set_instructions", "save_skill", "save_element"}),
    "share": frozenset({"preview", "review"}),
    "published": frozenset({"edit", "comment"}),
    "auto_plug": None,
    "feed": frozenset({"create", "update"}),
    "renewal": None,
    "support": None,
}


def _in(gates: dict, action: Any) -> bool:
    if action.kind not in gates:
        return False
    ops = gates[action.kind]
    return ops is None or getattr(action, "op", None) in ops


def needs_click(action: Any, turn: bool, chat: bool) -> bool:
    """Whether ``action`` waits for the click (module docstring); ``turn``/``chat``: this turn / this chat took
    outside text in."""
    if action.kind == "share" and getattr(action, "op", "") == "chat":
        return True
    if action.kind == "schedule" and action.op == "duplicate" and not action.at.strip():
        return False  # a copy on the board, sent nowhere
    if action.kind == "repeat" and action.every == "stop":
        return False
    if action.kind == "posting_times":  # only new words that go out; times, switches off and a cleared text run
        return chat and (bool((action.finisher_text or "").strip()) or action.finisher_on is True)
    return (turn and _in(TURN_GATED, action)) or (chat and _in(CHAT_GATED, action))


def places(action: Any) -> bool:
    """A create that schedules its own new posts (``place``: a time or free slots, ``publish``)."""
    place = getattr(action, "place", None)
    return action.kind == "create" and place is not None and place.publish and place.where in ("free_slots", "at")


def held_numbers(state: Any, actions: list, invocation_id: Optional[str]) -> tuple[list[int], list[int]]:
    """``(actions held whole, creates whose placing is held)``, 1-based (module docstring)."""
    from app.agents.generation_turn import generation_id
    from app.agents.graph.pipeline.carousel import mcp_run
    from app.agents.shared.outside_text import chat_took_in, took_in

    if mcp_run(state) or generation_id(state) is not None:
        return [], []
    turn, chat = took_in(state, invocation_id), chat_took_in(state, invocation_id)
    whole = [n for n, a in enumerate(actions, 1) if needs_click(a, turn, chat)]
    placing = [n for n, a in enumerate(actions, 1) if turn and places(a)]
    if whole or placing:
        logger.info("[GRAPH:v2] click gate: held %s, placing held %s (outside text: turn %s, chat %s)",
                    whole, placing, turn, chat)
    return whole, placing


# --------------------------------------------------------------------------- #
# Held in the turn
# --------------------------------------------------------------------------- #
def _names(ref: Any, made: dict) -> list[str]:
    """The posts ``ref`` names: a ``$N`` the ones action N made (``"id:<board id>"``), any other itself."""
    text = str(ref or "").strip()
    if text.startswith("$") and text[1:].isdigit():
        return [f"id:{pid}" for pid in made.get(int(text[1:])) or []]
    return [text]


def names_several(action: dict, made: dict) -> bool:
    """An action on one post (``target``) whose ``$N`` made more than one: refused (:data:`SEVERAL_LINE`)."""
    return bool(action.get("target")) and len(_names(action["target"], made)) > 1


def pinned(action: dict, made: dict) -> dict:
    """``action`` with each ``$N`` post ref named by the posts action N made: the click's turn has no batch to read
    them from."""
    out = dict(action)
    if out.get("targets"):
        out["targets"] = [name for ref in out["targets"] for name in _names(ref, made)]
    if out.get("target"):
        out["target"] = (_names(out["target"], made) or [""])[0]
    return out


def on_its_account(state: Any, action: dict) -> Optional[dict]:
    """A held finisher, or a held bio, writing profile or posting language (``PAGE_SECTIONS``), with the account it is
    offered for: the chat's, when it names none, may be another by the click. None when the chat has none to take."""
    from app.agents.graph.agent_v2.account_reads import pick_account
    from app.agents.graph.agent_v2.validate import PAGE_SECTIONS

    one_accounts = action.get("kind") == "posting_times" or (
        action.get("op") == "set_instructions" and action.get("section") in PAGE_SECTIONS)
    if not one_accounts or str(action.get("account") or "").strip():
        return action
    account, _refused = pick_account(state, "")
    return {**action, "account": account} if account else None


def placing_actions(action: dict, post_ids: list[str]) -> list[dict]:
    """The schedule ops a held create's ``place`` stands for, on the posts it made."""
    place = action.get("place") or {}
    refs = [f"id:{pid}" for pid in post_ids]
    if not refs:
        return []
    common = {"kind": "schedule", "day_only": bool(place.get("day_only")), "at_zone": place.get("at_zone") or ""}
    if place.get("where") == "free_slots":
        return [{**common, "op": "next_slot", "targets": refs, "from_day": place.get("from_day") or "",
                 "until_day": place.get("until_day") or ""}]
    times = list(place.get("at") or [])
    if len(times) > 1:  # one each, in order; a post past the last time stays on the board
        return [{**common, "op": "schedule", "targets": [ref], "at": at} for ref, at in zip(refs, times)]
    return [{**common, "op": "schedule", "targets": refs, "at": (times or [""])[0]}]


def _label(action: dict) -> str:
    return str(action.get("op") or action.get("kind") or "")


def _post_name(state: Any, ref: str) -> str:
    """A board post as its first words, so the card says which post; any other ref as it is."""
    if ref.startswith("id:"):
        post = next((p for p in state.get("posts") or [] if isinstance(p, dict) and str(p.get("id")) == ref[3:]), None)
        words = " ".join(str((post or {}).get("post") or "").split())
        if words:
            return words[:60] + ("…" if len(words) > 60 else "")
    return ref


def _account_name(state: Any, account: str) -> str:
    """"X @me" — a connected account as the user knows it; any other id as it is."""
    from app.agents.shared.connected_accounts import connected_accounts
    from app.agents.shared.networks import account_handle, network_name

    found = next((a for a in connected_accounts(state) if str(a.get("id")) == account), None)
    if found is None:
        return account
    return f"{network_name(found.get('platform'))} {account_handle(found.get('platform'), found.get('username'))}".strip()


def _instant(state: Any, at: str, zone_name: Any, day_only: bool) -> str:
    """A held time as the instant it stands for (``YYYY-MM-DDTHH:MM`` in its own zone, else the chat's), so the
    card shows it as every scheduled time in the chat is shown: the reader's zone and locale. A day alone stays a
    day; a time it cannot read stays as written."""
    from app.agents.graph.agent_v2.named_zone import zone_of
    from app.agents.graph.pipeline.schedule_ops import chat_zone

    text = str(at or "").strip()
    if day_only:
        return text[:10]
    try:
        said = datetime.fromisoformat(text)
    except ValueError:
        return text
    if said.tzinfo is None:
        said = said.replace(tzinfo=zone_of(zone_name) or chat_zone(state))
    return said.astimezone(timezone.utc).isoformat()


def _fields(state: Any, action: dict) -> dict:
    """What the card shows of ``action``: the fields it sets, posts by their words, a time as its instant."""
    from app.agents.graph.agent_v2.actions import Batch

    try:
        shown = Batch.model_validate({"actions": [action]}).actions[0].model_dump(exclude_defaults=True)
    except Exception:  # noqa: BLE001 — a stored action that no longer validates is shown as kept
        shown = dict(action)
    shown = {k: v for k, v in shown.items() if k not in ("kind", "op")}
    if shown.get("targets"):
        shown["targets"] = [_post_name(state, str(r)) for r in shown["targets"]]
    if shown.get("target"):
        shown["target"] = _post_name(state, str(shown["target"]))
    if shown.get("account"):
        shown["account"] = _account_name(state, str(shown["account"]))
    if isinstance(shown.get("at"), str) and shown["at"].strip():
        shown["at"] = _instant(state, shown["at"], shown.pop("at_zone", ""), bool(shown.pop("day_only", False)))
    return shown


def card(state: Any, offer_id: str, actions: list[dict], expires_at: str) -> dict:
    """The reply's ``connector_approval`` card for the held actions (``schemas.session.ActionCard``)."""
    labels = list(dict.fromkeys(_label(a) for a in actions))
    args = _fields(state, actions[0]) if len(actions) == 1 else {
        f"{n}. {_label(a)}": _fields(state, a) for n, a in enumerate(actions, 1)}
    return {"kind": "connector_approval", "offer_id": offer_id, "expires_at": expires_at, "connection_ids": [],
            "connector": {"connection_id": "", "connector": POSTORY, "provider_slug": None,
                          "tool": ", ".join(labels), "args": args, "destructive": False, "can_always": False,
                          "status": "pending"}}


def _offers(state: Any) -> dict[str, dict]:
    kept = state.get(HELD_KEY)
    return {k: v for k, v in kept.items() if isinstance(v, dict)} if isinstance(kept, dict) else {}


def hold(state: Any, actions: list[dict]) -> Optional[dict]:
    """Keep ``actions`` for one click and log their card; the card, or None for nothing held."""
    from app.agents.graph.schedule_cards import log_cards

    if not actions:
        return None
    offer_id = str(uuid.uuid4())
    expires_at = (datetime.now(timezone.utc) + HELD_FOR).isoformat()
    offers = {**_offers(state), offer_id: {"actions": actions, "status": "pending", "expires_at": expires_at}}
    state[HELD_KEY] = dict(list(offers.items())[-MAX_HELD:])
    made = card(state, offer_id, actions, expires_at)
    log_cards(state, [made])
    logger.info("[GRAPH:v2] click gate: %d action(s) wait for a click (offer %s)", len(actions), offer_id)
    return made


# --------------------------------------------------------------------------- #
# The click
# --------------------------------------------------------------------------- #
def _status(offer: dict, now: datetime) -> str:
    status = str(offer.get("status") or "pending")
    try:
        lapsed = datetime.fromisoformat(str(offer.get("expires_at"))) <= now
    except ValueError:
        lapsed = True
    return "expired" if status == "pending" and lapsed else status


def statuses(state: Any) -> dict[str, str]:
    """Each held card's status now (the session GET's card read): pending, done, denied or expired."""
    now = datetime.now(timezone.utc)
    return {offer_id: _status(offer, now) for offer_id, offer in _offers(state).items()}


def is_held_offer(state: Any, offer_id: str) -> bool:
    return bool(offer_id) and offer_id in _offers(state)


async def answer_click(ctx: Any):
    """A held card's Approve or Deny (its offer in ``TURN_OFFER_ID_KEY``): Approve on a live card puts its actions
    in this turn's batch and routes to the executor; anything else is one line, no model, not billed."""
    from app.agents.graph.agent_v2.apply_tool import BATCH_KEY, turn_id
    from app.agents.graph.intent_router import ASSIST_ROUTE
    from app.agents.graph.pipeline.usage_state import mark_noop
    from app.agents.graph.reply_language import localize_reply
    from app.agents.shared import tool_connectors as tc
    from app.agents.shared.constants import TURN_OFFER_ID_KEY

    state = ctx.state
    offer_id = str(state.get(TURN_OFFER_ID_KEY) or "")
    offers = _offers(state)
    offer = offers.get(offer_id) or {}
    live = _status(offer, datetime.now(timezone.utc)) == "pending" and bool(offer.get("actions"))
    approve = state.get(tc.DECISION_KEY) in ("approve", "approve_always")
    logger.info("[GRAPH:v2] click gate: offer %s %s (live %s)", offer_id, "approve" if approve else "deny", live)
    if not live or not approve:
        if live:
            state[HELD_KEY] = {**offers, offer_id: {**offer, "status": "denied"}}
        mark_noop(state)
        yield Event(message=await localize_reply(state, DENIED_LINE if live else SPENT_LINE))
        return
    # Spent before it runs: a second click, or a retry of this turn, never runs it twice.
    state[HELD_KEY] = {**offers, offer_id: {**offer, "status": "done"}}
    state[BATCH_KEY] = {"turn": turn_id(state, getattr(ctx, "invocation_id", None)), "actions": list(offer["actions"]),
                        "message": "", "said_beside": False, "held": []}
    state["_turn_intent"] = ASSIST_ROUTE  # as agent_source sets it for the batch's adapters
    yield Event(route=HELD_ROUTE)


__all__ = ["CHAT_GATED", "CLICK_LINE", "HELD_KEY", "HELD_ROUTE", "SEVERAL_LINE", "TURN_GATED", "answer_click",
           "card", "held_numbers", "hold", "is_held_offer", "names_several", "needs_click", "on_its_account", "pinned",
           "placing_actions", "places", "statuses"]
