"""Request execution context and subscription calls. Excluded from production images."""
from __future__ import annotations

import contextlib
import contextvars
import logging
import threading
from dataclasses import dataclass, field
from typing import Any, Optional

from app.services.llm.local_ai_contracts import API, OLLAMA, PROVIDER_OF, PROVIDERS, engine_of
from app.services.llm.local_ai_errors import LIMITED, LOGGED_OUT, READY, UNAVAILABLE, SubscriptionError
from local_ai import catalogue

logger = logging.getLogger(__name__)
MIN_TIMEOUT_S = 90.0
TIER_TIMEOUT_S = {"writing": 240, "chat": 180, "fast": 120}
@dataclass
class _Turn:
    base_selection: tuple[str, Optional[str]] = (API, None)
    #: The turn's first subscription refusal: every later call on a subscription raises it at once
    #: (no retry, no second wait), and the turn ends with it (``raise_if_failed``) even when a
    #: step's broad ``except`` stepped past it.
    failed: Optional["SubscriptionError"] = None
    #: ``(provider, code)`` refusals the turn's own reply already says (a failed picture's line): not said twice.
    told: set = field(default_factory=set)
    #: The model calls a subscription answered in the turn, by model: its bill keeps them (:func:`turn_usage`).
    calls: dict = field(default_factory=dict)
    call_providers: dict = field(default_factory=dict)
    billing: Optional[dict] = None
    history_ids: Optional[tuple[str, str]] = None
    lock: Any = field(default_factory=threading.RLock)


_TURN: contextvars.ContextVar[Optional[_Turn]] = contextvars.ContextVar("local_ai_turn", default=None)

# Graph tasks share the turn/preset base. Explicit request scopes and action overrides stay task local.
_SOURCE = contextvars.ContextVar("local_ai_source", default=None)
_ACTION = contextvars.ContextVar("local_ai_action", default=None)


def selection():
    held = _TURN.get()
    return _ACTION.get() or _SOURCE.get() or (held.base_selection if held is not None else (API, None))


@contextlib.contextmanager
def turn():
    if _TURN.get() is not None:
        yield
        return
    token = _TURN.set(_Turn())
    chosen = _SOURCE.set(None)
    action = _ACTION.set(None)
    try:
        yield
    finally:
        _ACTION.reset(action)
        _SOURCE.reset(chosen)
        _TURN.reset(token)


@contextlib.contextmanager
def source(engine):
    with turn():
        token = _SOURCE.set((engine, None))
        action = _ACTION.set(None)
        try:
            yield
        finally:
            _ACTION.reset(action)
            _SOURCE.reset(token)


def rebind(state):
    if state is None:
        return
    from app.agents.slug_compat import base_model_slug
    slug = base_model_slug(state)
    held = _TURN.get()
    if held is not None:
        with held.lock:
            held.base_selection = (engine_of(slug), catalogue.writer_of(slug))


def rebind_action(slug):
    _ACTION.set((engine_of(slug), catalogue.writer_of(slug)) if slug else None)


def act_engine(slug=None, *, picked=False):
    if slug in PROVIDER_OF:
        return PROVIDER_OF[slug]
    if slug and picked:
        return None
    engine = selection()[0]
    return None if engine == API else engine


def call_writer(engine):
    chosen, writer = selection()
    return writer if chosen == engine else None


async def resolve_engine():
    return act_engine()


async def engine_for_call(pinned=None):
    engine = pinned if pinned is not None else selection()[0]
    if engine == API:
        return None
    held = _TURN.get()
    if held is not None and held.failed is not None:
        raise held.failed
    from app.services.loop_safe_locks import run_off_loop
    row = (await run_off_loop(catalogue.status)).get(engine) or {}
    if row.get("state") != READY:
        raise failed(SubscriptionError(engine, row.get("state") or UNAVAILABLE, resets_at=row.get("resets_at")))
    return engine


def uses_subscription():
    return act_engine() is not None

def turn_usage() -> dict[str, Any]:
    """The turn's model calls a subscription answered: ``{"calls": {model: n}}`` ({} outside a turn)."""
    held = _TURN.get()
    return {"calls": dict(held.calls), "call_providers": {p: dict(c) for p, c in held.call_providers.items()}} if held is not None else {}


def _answered(engine: str, model: Optional[str], what: str) -> None:
    """One call a subscription answered: its ``[CREDITS]`` line (0 credits), counted on the turn."""
    model = model or f"{engine}-subscription"
    held = _TURN.get()
    if held is not None:
        with held.lock:
            held.calls[model] = held.calls.get(model, 0) + 1
            by_model = held.call_providers.setdefault(engine, {})
            by_model[model] = by_model.get(model, 0) + 1
    logger.info("[CREDITS] subscription=%s %s model=%s credits=0", engine, what, model)


def failed(exc: "SubscriptionError") -> "SubscriptionError":
    """``exc`` noted on the turn (its first one kept); returned to raise."""
    held = _TURN.get()
    if held is not None and held.failed is None:
        held.failed = exc
    return exc


def forgive(exc: "SubscriptionError") -> None:
    """An optional step's own refusal its caller stepped past (``exc``), off the turn, so the turn's later calls are
    tried — unless it says the subscription cannot answer now (logged out, limited, unavailable)."""
    held = _TURN.get()
    if held is not None and held.failed is exc and exc.code not in (LOGGED_OUT, LIMITED, UNAVAILABLE):
        held.failed = None


def told(provider: str, code: str) -> None:
    """The turn's reply says ``provider``'s ``code`` itself: :func:`raise_if_failed` does not end the turn with it."""
    held = _TURN.get()
    if held is not None:
        with held.lock:
            held.told.add((provider, code))


def raise_if_failed() -> None:
    """Raise the turn's subscription refusal, if a call met one the reply has not said."""
    held = _TURN.get()
    if held is not None and held.failed is not None and (held.failed.provider, held.failed.code) not in held.told:
        raise held.failed


from app.services.llm.purpose import tuning_for

def call_timeout(timeout: Optional[float]) -> float:
    """A single call's deadline on the local engine: the caller's, never under :data:`MIN_TIMEOUT_S`."""
    return max(float(timeout or 0), MIN_TIMEOUT_S)


# --------------------------------------------------------------------------- #
# The calls (the adapter's)
# --------------------------------------------------------------------------- #
async def generate(llm_request: Any, engine: str, tier: str, stream: bool, effort: Optional[str] = None,
                   writer: Optional[str] = None):
    """An ADK model call on ``engine``: its ``LlmResponse``s. ``writer``: its writing tier's (:func:`writer_of`)."""
    from local_ai import adk
    if PROVIDERS[engine].transport == OLLAMA:
        from app.services.llm.local_ai_access import current_ollama
        from local_ai import ollama
        calls = ollama.generate(llm_request, config=current_ollama(), model=writer, tier=tier, stream=stream,
                                effort=effort)
    else:
        calls = adk.generate(llm_request, provider=engine, tier=tier, stream=stream, effort=effort,
                             timeout=TIER_TIMEOUT_S.get(tier, TIER_TIMEOUT_S["chat"]), writer=writer)
    try:
        async for response in calls:
            if not response.partial:
                _answered(engine, getattr(response, "model_version", None), f"call=agent tier={tier}")
                await persist_usage()
            yield response
    except SubscriptionError as exc:
        raise failed(exc)


async def complete(engine: str, **kwargs: Any):
    """A single call on ``engine`` (``LLMClient.complete_result``'s arguments): an ``LLMResult``; a writing-tier
    one (the post assistant) writes with the turn's writer (:func:`call_writer`)."""
    from local_ai import single
    try:
        if PROVIDERS[engine].transport == OLLAMA:
            from app.services.llm.local_ai_access import current_ollama
            from local_ai import ollama
            result = await ollama.complete(config=current_ollama(), model=call_writer(engine), **kwargs)
        else:
            result = await single.complete(provider=engine, writer=call_writer(engine), **kwargs)
    except SubscriptionError as exc:
        raise failed(exc)
    purpose = kwargs.get("purpose") or "-"
    _answered(engine, getattr(result, "model", None), f"call=single purpose={purpose} tier={tuning_for(purpose).role}")
    await persist_usage()
    return result


async def search(engine: str, query: str) -> dict:
    """``{content, sources: [{url, title}]}`` from the subscription's own web search."""
    from local_ai import bridge
    try:
        found = await bridge.search(engine, query)
    except SubscriptionError as exc:
        raise failed(exc)
    logger.info("[CREDITS] subscription=%s web_search sources=%d credits=0", engine, len(found.get("sources") or []))
    return found


def message_provider() -> Optional[str]:
    """The message's original effective provider, independent of temporary action settings."""
    held = _TURN.get()
    if held is not None and held.billing is not None:
        return None if held.billing.get("paid_chat") else held.billing.get("chat_provider")
    return act_engine()


async def bind_history(state: Any, user_id: str, session_id: str) -> None:
    """Capture before one-off restoration and persist answered-call facts on the owning session."""
    rebind(state)
    held = _TURN.get()
    if held is None:
        return
    from app.services.turn_subscription import history
    from app.services.loop_safe_locks import run_off_loop

    await resolve_engine()
    held.billing = await run_off_loop(history, state, user_id=str(user_id), session_id=session_id)
    held.calls = dict(held.billing.get("calls") or {})
    held.call_providers = {p: dict(c) for p, c in (held.billing.get("call_providers") or {}).items()}
    held.history_ids = (str(user_id), session_id)
    if held.billing.get("chat_provider") is None and not held.billing.get("model_slug"):
        held.billing["chat_provider"] = act_engine()
    # Before Runner loads its session, retain original message facts as a Redis-loss fallback.
    from app.services.adk_session import update_session_state
    from app.services.turn_subscription import BILLING_KEY

    await update_session_state(str(user_id), session_id, {BILLING_KEY: dict(held.billing)}, with_events=False)
    await persist_usage()


def note_paid_chat(paid: bool) -> None:
    held = _TURN.get()
    if held is not None and held.billing is not None and paid:
        held.billing["paid_chat"] = True


async def persist_usage() -> None:
    held = _TURN.get()
    if held is None or held.billing is None or held.history_ids is None:
        return
    from app.services.loop_safe_locks import run_off_loop
    from app.services.turn_subscription import checkpoint

    with held.lock:
        held.billing.update(turn_usage())
        held.billing["sequence"] = int(held.billing.get("sequence") or 0) + 1
        snapshot = dict(held.billing)
    await run_off_loop(checkpoint, snapshot, *held.history_ids)



def current_history(state, user_id, session_id):
    held = _TURN.get()
    task = (state.get("_turn") or {}).get("task_id") if state is not None else None
    if (held is not None and held.billing is not None and task
            and held.billing.get("task_id") == task and held.history_ids == (str(user_id), session_id)):
        with held.lock:
            return {**held.billing, **turn_usage()}
    return None
