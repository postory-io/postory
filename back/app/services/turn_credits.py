"""What the chat turn running now owes: its meter.

A turn is billed once, at its end (``turn_finish``), for what it did (``plans.turn_price``). Each
priced act is noted where it really happens — a post written and kept (``dispatch``), a page or a
video read (``context.read_turn_link``), a web search, a photo read — under its own key, so the
same act noted twice is charged once:

* in the turn's session state (:data:`TURN_CHARGES_KEY`, one entry a key, so parallel tool calls'
  deltas merge), which the runner's merge turns into the bill (:func:`parts_of`);
* in the turn's :class:`TurnMeter`, held by the process that runs it (:func:`metered`).

Before an act runs it is reserved (:func:`reserve`): under the user's credits lock the balance,
less what the turn already owes and has reserved, must cover it, else the act does not run and the
user reads :func:`refusal_line`. The reservation lives in the meter alone — no row, no lock held
across a network call — and becomes the act's charge or is released. Every other gate the turn
passes meanwhile (an image, a format, a refresh, a publish) reads the balance less
:func:`owed_by` (``publish_credits_available``, ``check_credit_limit``), so a post and its image
together never pass what the user has. Without a meter (no turn runs here) nothing is owed and a
reservation always holds.

A user's other turns race by at most their own turn (``sessions.chat``): no lock spans two.
"""

from __future__ import annotations

import itertools
import logging
import math
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Iterable, Iterator, Mapping, Optional
from uuid import UUID

from app.plans import SUBSCRIPTION_PART, turn_total

logger = logging.getLogger(__name__)

#: The turn's acts, ``{key: {"part", "seconds"?, "model"?}}`` (``model``: a post's writer); emptied as each turn starts (``sessions.chat``, ``routing``).
TURN_CHARGES_KEY = "_turn_charges"
#: Why a turn runs on fewer credits than its message costs (``sessions.chat._check_turn_credits``): the
#: Fix & Format skill chosen for it, the answer to a refresh the last turn priced, or the Create image
#: window's message, whose image alone is paid for; None otherwise.
UNDER_FLOOR_KEY = "_turn_under_floor"
UNDER_FLOOR_FORMAT = "format"
UNDER_FLOOR_REFRESH = "refresh"
UNDER_FLOOR_IMAGE = "image"
#: The structured code of an act refused for credits (a link's reason, a tool's error).
CREDIT_LIMIT = "credit_limit"
#: The acts that bring outside material into the chat: a turn that then did what was asked pays for them,
#: a free action's too (photos are paid for whatever the turn did).
READ_PARTS = ("links", "youtube", "web_search")
BUY_CREDITS_PATH = "/settings/billing?buy=credits"
#: The page a plan is chosen on (``plan_limit``: another plan has it).
PLAN_PATH = "/settings/billing"
#: Told a model with a refusal it relays: the web shows the link as a button only when it is kept.
KEEP_BUY_LINK_NOTE = (
    "Give the user the [Buy credits](...) link exactly as written, its address unchanged."
)


from app.services.turn_subscription import PRICE_KEYS, SUB, parts_of, photo_parts, stopped_parts


def _engine(slug: Optional[str] = None, picked: bool = False) -> Optional[str]:
    from app.services.llm import local_ai

    return local_ai.act_engine(slug, picked=picked)


def local_chat_provider() -> Optional[str]:
    from app.services.llm import local_ai

    return local_ai.message_provider()


def _chat_sub(meter: Optional[TurnMeter]) -> Optional[str]:
    """The local subscription the turn's message runs on at no price: the engine now, unless the message is
    already paid (:attr:`TurnMeter.paid_chat`); None for the API and always off."""
    return None if meter is not None and meter.paid_chat else local_chat_provider()


def on_subscription(acts: Mapping[str, Mapping[str, Any]], slug: Optional[str] = None,
                    picked: bool = False) -> dict[str, dict]:
    """Apply the execution source selected before reservation; paid operations stay paid."""
    from app.services.llm import local_ai
    return local_ai.mark_acts(acts, local_ai.act_engine(slug, picked=picked))


def _resolved_acts(acts: Mapping[str, Mapping[str, Any]], engine: Optional[str]) -> dict[str, dict]:
    from app.services.llm import local_ai
    return local_ai.mark_acts(acts, engine)


def acted(parts: Optional[Mapping[str, Any]], versions: int = 0) -> bool:
    """Whether a turn billed ``parts`` finished an act: priced, or done on a subscription at no price."""
    free = set((parts or {}).get(SUBSCRIPTION_PART) or {}) - {"provider", "providers", "chat", "calls", "call_providers"}
    return bool(versions or free or set(parts or {}) - PRICE_KEYS - {SUBSCRIPTION_PART})


def message_price() -> float:
    """The message's own price in the turn running here: nothing on a local subscription."""
    return 0.0 if _chat_sub(_meter()) else turn_total({"model": chat_model()})


def price_by(slug: Optional[str]) -> None:
    """The model the turn running here answers with, its price's for the whole turn (the default's with none)."""
    from app.services.chat_prices import default_slug

    meter = _meter()
    if meter is not None:
        meter.model = slug or default_slug()


def chat_model() -> Optional[str]:
    """:func:`price_by`'s model; None with no turn here."""
    meter = _meter()
    return meter.model if meter is not None else None


def post_acts(keys: Iterable[Any], model: Optional[str]) -> dict[str, dict]:
    """New posts ``model`` writes, one a key, as :func:`reserve` and :func:`charge` take them."""
    return {str(key): {"part": "posts", **({"model": model} if model else {})} for key in keys}


def bill_parts(charges: Optional[Mapping[str, Any]], *, photos_only: bool = False) -> dict[str, Any]:
    """The parts the turn running here is billed (``agent_runner``'s merge): :func:`parts_of` (or
    :func:`photo_parts`) with what it did on a local subscription — its message, versions and model calls."""
    from app.services.llm import local_ai

    meter = _meter()
    extras = {"chat_sub": _chat_sub(meter), "calls": local_ai.turn_usage().get("calls"),
              "call_providers": local_ai.turn_usage().get("call_providers"), "provider": _engine(),
              "model": chat_model()}
    if photos_only:
        return photo_parts(charges, **extras)
    return parts_of(charges, free_versions=meter.free_versions if meter is not None else 0, **extras)


@dataclass
class TurnMeter:
    """One running turn's acts and reservations (module docstring)."""

    user_id: str
    #: The model that answers the turn (:func:`price_by`).
    model: Optional[str] = None
    charges: dict[str, dict] = field(default_factory=dict)
    holds: dict[int, tuple[dict[str, dict], int]] = field(default_factory=dict)
    versions: int = 0
    #: Network versions written on a local subscription: at no price (:func:`add_versions`).
    free_versions: int = 0
    chat: bool = False
    #: The message is paid: an edit or a batch reserved it (``chat``) while on an API model, though the turn ends
    #: back on a local subscription (``executor.end_switches``) — :func:`_chat_sub`.
    paid_chat: bool = False
    #: A web search or a photo look of this turn was refused for credits (:func:`answer_is_free`).
    refused: bool = False
    #: An act of this turn passed its generation's ``max_credits`` (:func:`over_budget`).
    over_budget: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)

    def total(self, extra: Optional[Mapping[str, dict]] = None, versions: int = 0) -> float:
        """What the turn costs as it stands, with ``extra`` acts added; 0 while it did nothing priced."""
        acts, count = {**self.charges, **(extra or {})}, self.versions + versions
        for held, held_versions in self.holds.values():
            acts.update(held)
            count += held_versions
        if not acts and not count and not self.chat:
            return 0.0
        return turn_total(parts_of(acts, count, chat_sub=_chat_sub(self), model=self.model))


_METER: ContextVar[Optional[TurnMeter]] = ContextVar("turn_credit_meter", default=None)
_IDS = itertools.count(1)


@contextmanager
def metered(user_id: Any) -> Iterator[TurnMeter]:
    """The meter of the turn run inside the block (its tasks and worker threads share it)."""
    meter = TurnMeter(str(user_id))
    token = _METER.set(meter)
    try:
        yield meter
    finally:
        _METER.reset(token)


def _meter() -> Optional[TurnMeter]:
    return _METER.get()


def owed_by(user_id: Any) -> float:
    """What the turn running here owes and has reserved, when it is this user's; else 0."""
    meter = _meter()
    if meter is None or meter.user_id != str(user_id):
        return 0.0
    with meter.lock:
        return meter.total()


def cost_with(acts: Mapping[str, Mapping[str, Any]]) -> float:
    """What the turn running here would cost with ``acts`` done too; nothing is reserved. 0 with no meter."""
    meter = _meter()
    if meter is None:
        return 0.0
    with meter.lock:
        return meter.total({str(key): dict(act) for key, act in acts.items()})


def owed_by_turn() -> float:
    """:func:`owed_by` whoever's turn runs here; 0 with none."""
    meter = _meter()
    if meter is None:
        return 0.0
    with meter.lock:
        return meter.total()


def snapshot() -> dict[str, Any]:
    """What the turn running here has done so far, as a generation's receipt keeps it
    (``post_generation_receipts``): no reservation still held is in it."""
    meter = _meter()
    if meter is None:
        return {}
    with meter.lock:
        return {"charges": {key: dict(entry) for key, entry in meter.charges.items()},
                "versions": meter.versions, "chat": meter.chat,
                **({"model": meter.model} if meter.model else {}),
                **({"free_versions": meter.free_versions} if meter.free_versions else {}),
                **({SUB: sub} if (sub := _chat_sub(meter)) else {})}


def over_budget() -> bool:
    """Whether an act of the turn running here was refused by its generation's own ``max_credits``:
    buying credits changes nothing about it, so no line or note of the turn offers them."""
    meter = _meter()
    return meter is not None and meter.over_budget


def refused_by_budget() -> None:
    """Note that another gate (a format, an image) refused by its generation's limit (:func:`over_budget`)."""
    meter = _meter()
    if meter is not None:
        meter.over_budget = True


def refused_read() -> None:
    """Note that a read charged on its own (a video, ``videos.notes``) was refused for credits
    (:func:`answer_is_free`)."""
    meter = _meter()
    if meter is not None:
        meter.refused = True


def unpriced_base() -> float:
    """The message's own price while :func:`owed_by` does not hold it yet (a turn that did nothing
    priced): an offer the user clicks after this turn is priced against the balance less it. None on a
    local subscription."""
    return 0.0 if owes_message() or _chat_sub(_meter()) else turn_total({"model": chat_model()})


def owes_message() -> bool:
    """Whether the turn running here already owes its message (it did something priced)."""
    meter = _meter()
    if meter is None:
        return False
    with meter.lock:
        return bool(meter.total())


def charged(state: Any) -> dict[str, dict]:
    kept = state.get(TURN_CHARGES_KEY) if state is not None else None
    return dict(kept) if isinstance(kept, dict) else {}


def turn_acts(state: Any) -> dict[str, dict]:
    """Every act the turn noted, for its bill: the meter's and the state's, each once."""
    meter = _meter()
    return {**(meter.charges if meter is not None else {}), **charged(state)}


def charge(state: Any, charges: Mapping[str, Mapping[str, Any]]) -> None:
    """Note ``charges`` (``{key: {"part", …}}``) as done in this turn."""
    new = {str(key): dict(entry) for key, entry in charges.items()}
    if not new:
        return
    meter = _meter()
    if meter is not None:
        with meter.lock:
            meter.charges.update(new)
    if state is not None:
        state[TURN_CHARGES_KEY] = {**charged(state), **new}


def add_versions(count: int) -> None:
    """``count`` network versions written (the state's own counter is the bill's)."""
    meter = _meter()
    if meter is not None and count > 0:
        free = bool(_engine())
        with meter.lock:
            if free:
                meter.free_versions += count
            else:
                meter.versions += count


def noted_reads(state: Any) -> bool:
    """Whether the turn noted a priced read: a page, a video or a web search."""
    return any(entry.get("part") in READ_PARTS for entry in turn_acts(state).values())


def photo_act(photo_id: Any) -> dict[str, dict]:
    """One photo read at the user's ask, as :func:`reserve` and :func:`charge` take it (on the subscription
    the turn reads it with, :func:`on_subscription`)."""
    return on_subscription({f"photo:{photo_id}": {"part": "photos"}})


@dataclass(frozen=True)
class Shortfall:
    """An act refused: what the turn would cost with it, and the credits left for the whole turn —
    of the balance, or (``budget``) of its generation's ``max_credits``."""

    cost: float
    balance: float
    budget: bool = False


class Hold:
    """A reservation (module docstring): :meth:`settle` with the acts that really happened, or
    :meth:`release`. Either ends it; a second call does nothing."""

    def __init__(self, hold_id: Optional[int] = None, meter: Optional[TurnMeter] = None,
                 engine: Optional[str] = None) -> None:
        self._id, self._meter, self._engine = hold_id, meter, engine

    def release(self) -> None:
        meter, self._meter = self._meter, None
        if meter is not None:
            with meter.lock:
                meter.holds.pop(self._id, None)

    def settle(self, state: Any, charges: Mapping[str, Mapping[str, Any]]) -> None:
        charge(state, _resolved_acts(charges, self._engine))  # before the release: the turn never reads as owing less in between
        self.release()


def _try_reserve(meter: TurnMeter, hold_id: int, gone: threading.Event, acts: Mapping[str, dict], versions: int,
                 chat: bool, sub: Optional[str] = None) -> Hold | Shortfall:
    from app.database import SessionLocal
    from app.models.user import User
    from app.services.plan_limits import enforcement_active
    from app.services.plan_limits.extra_credits import acquire_credits_lock
    from app.services.publish_credits import publish_credits_available

    db = SessionLocal()
    try:
        user = db.get(User, UUID(meter.user_id))
        free = user is None or not enforcement_active(user)
        if not free:
            # Two acts of one turn, or an act and an image, never pass on the same credits.
            acquire_credits_lock(db, user.id)
        left = float("inf") if free else publish_credits_available(db, user)  # less what the turn owes
        from app.services import post_generations

        budget = post_generations.budget_left(db)  # its generation's, an unlimited plan's too; its lock taken last
        with meter.lock:
            before = meter.total()
            if chat and not (before or acts or versions):
                cost = 0.0 if sub else turn_total({"model": meter.model})
            else:
                cost = meter.total(acts, versions)
            # What costs nothing on a local subscription is never refused, the balance below zero too.
            free = cost <= before + 1e-9 and (sub or any(act.get(SUB) for act in acts.values()))
            if free:
                short = None
            elif cost - before > left + 1e-9:
                short = Shortfall(cost=cost, balance=max(0.0, left + before))
            elif budget is not None and cost > budget + 1e-9:
                meter.over_budget = True
                short = Shortfall(cost=cost, balance=max(0.0, budget), budget=True)
            else:
                short = None
            if short is not None and any(act.get("part") in ("web_search", "photos") for act in acts.values()):
                meter.refused = True
            if short is None:
                if chat:
                    meter.chat = True
                    meter.paid_chat = meter.paid_chat or not sub
                if not gone.is_set():
                    meter.holds[hold_id] = ({str(k): dict(v) for k, v in acts.items()}, versions)
    finally:
        db.close()  # ends the transaction: the lock goes with it
    if short is None:
        return Hold(hold_id, meter, sub)
    post_generations.note_refusal(
        post_generations.BUDGET_EXCEEDED if short.budget else CREDIT_LIMIT, short.cost, short.balance)
    return short


async def reserve(acts: Mapping[str, Mapping[str, Any]], *, versions: int = 0, chat: bool = False) -> Hold | Shortfall:
    """Reserve ``acts`` (and ``versions`` network versions) before they run, or the shortfall that
    refuses them. ``chat``: the turn's message alone counts too (an edit)."""
    from app.services.loop_safe_locks import run_off_loop

    from app.services.llm import local_ai

    sub = local_ai.reservation_engine(acts)
    meter = _meter()
    if meter is None:
        return Hold(engine=sub)
    if sub:
        versions = 0  # written on the subscription: at no price (add_versions)
    hold_id, gone = next(_IDS), threading.Event()
    try:
        held = await run_off_loop(_try_reserve, meter, hold_id, gone, dict(acts), versions, chat, sub)
        if isinstance(held, Hold) and chat:
            from app.services.llm import local_ai

            local_ai.note_paid_chat(not sub)
            await local_ai.persist_usage()
        return held
    except BaseException:  # cancelled while the thread reads: nothing stays reserved
        with meter.lock:
            gone.set()
            meter.holds.pop(hold_id, None)
        raise


async def floor_refusal(state: Any) -> Optional[str]:
    """The line refusing a turn the Fix & Format skill let in under its message's price, once its
    request is another one; None when the turn may go on."""
    if state.get(UNDER_FLOOR_KEY) != UNDER_FLOOR_FORMAT:
        return None
    short = await reserve({}, chat=True)
    if isinstance(short, Shortfall):
        return refusal_line(short)
    short.release()
    return None


def answer_is_free(state: Any, versions: int) -> bool:
    """A turn that did nothing priced and whose message is not charged: one let in on a priced refresh or
    for an image that then only answered (the credits for it are not there), or one whose web search or photo look was refused
    for credits. An edit or a batch that reserved the message (``chat``) is charged."""
    if versions or turn_acts(state):
        return False
    meter = _meter()
    refused = meter is not None and meter.refused and not meter.chat and not meter.versions
    return refused or state.get(UNDER_FLOOR_KEY) in (UNDER_FLOOR_REFRESH, UNDER_FLOOR_IMAGE)


def buy_path(cost: Optional[float] = None, balance: Optional[float] = None) -> str:
    """The path that opens the Buy credits dialog in place, with the whole credits the act is short
    (``need``, at least 1) when its price and the balance are known: the web renders a link to it as
    a button (``MarkdownMedia``)."""
    if cost is None or balance is None:
        return BUY_CREDITS_PATH
    return f"{BUY_CREDITS_PATH}&need={max(1, math.ceil(round(cost - balance, 4)))}"


def buy_link(cost: Optional[float] = None, balance: Optional[float] = None, *, label: str = "Buy credits") -> str:
    """:func:`buy_path` as the chat's markdown link."""
    return f"[{label}]({buy_path(cost, balance)})"


def plan_link(label: str = "Start my plan now") -> str:
    """The chat's link of a trial's limit, which only starting its plan clears: the same address as the Buy credits
    link, which a trial's account answers with the window that starts the plan, in place (``BillingLimitProvider``)."""
    return f"[{label}]({BUY_CREDITS_PATH})"


def bigger_plan_link(slug: Optional[str]) -> str:
    """The chat's link of a feature only another plan has: ``slug``'s name on it; "" on the plan with the most."""
    from app.plans import get_plan

    return f"[Get the {get_plan(slug).name} plan]({PLAN_PATH})" if slug else ""


def needs_line(cost: float, balance: float) -> str:
    """The plain words of a refused act, with no link."""
    return f"This needs {_credits(cost)} and you have {round(balance, 2):g}."


def budget_line(cost: float, left: float) -> str:
    """The line of an act past its generation's ``max_credits``: no link, buying credits changes nothing."""
    return f"This needs {_credits(cost)} and this request's credit limit leaves {round(left, 2):g}."


def link_note() -> dict[str, str]:
    """The note a tool's refusal for credits carries: none past a generation's own limit (no link is given)."""
    return {} if over_budget() else {"note": KEEP_BUY_LINK_NOTE}


def _credits(amount: float) -> str:
    return f"{amount:g} credit{'' if amount == 1 else 's'}"


def refusal_line(short: Shortfall) -> str:
    """The user's line for a refused act: what it costs, what they have, and the Buy credits link on
    its own line; :func:`budget_line` past its generation's own limit."""
    if short.budget:
        return budget_line(short.cost, short.balance)
    return f"{needs_line(short.cost, short.balance)}\n\n{buy_link(short.cost, short.balance)}"


def limit_line(exc: Any) -> str:
    """:func:`refusal_line` of a gate's ``LimitExceeded`` (``plan_limits``): its numbers when it names them
    (``CreditShortfall``), else its own words."""
    if exc.code == "trial_limit":
        return f"{exc.upgrade_message}\n\n{plan_link()}"
    if exc.code == "plan_limit":
        return f"{exc.upgrade_message}\n\n{bigger_plan_link(exc.upgrade_to)}".strip()
    cost, balance = getattr(exc, "cost", None), getattr(exc, "balance", None)
    if exc.code != CREDIT_LIMIT and cost is not None and balance is not None:
        return budget_line(cost, balance)
    if cost is None or balance is None:
        return f"{exc.upgrade_message}\n\n{buy_link()}"
    return refusal_line(Shortfall(cost=cost, balance=balance))


__all__ = [
    "BUY_CREDITS_PATH", "CREDIT_LIMIT", "Hold", "KEEP_BUY_LINK_NOTE", "READ_PARTS", "SUB", "Shortfall", "TURN_CHARGES_KEY",
    "TurnMeter", "UNDER_FLOOR_FORMAT", "UNDER_FLOOR_IMAGE", "UNDER_FLOOR_KEY", "UNDER_FLOOR_REFRESH", "add_versions", "answer_is_free", "bill_parts", "chat_model",
    "budget_line", "buy_link", "buy_path", "charge", "charged", "cost_with", "floor_refusal", "limit_line", "link_note", "message_price", "metered", "needs_line", "on_subscription", "noted_reads", "over_budget", "owed_by", "owed_by_turn", "owes_message", "parts_of", "photo_act", "photo_parts", "post_acts", "price_by", "refusal_line", "refused_by_budget", "refused_read", "reserve", "snapshot", "turn_acts",
    "acted", "bigger_plan_link", "stopped_parts", "unpriced_base",
]
