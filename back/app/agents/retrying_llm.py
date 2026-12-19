"""LiteLlm with a bounded retry, a key chain and model failover.

Every chat/graph model runs through LiteLLM (`model_config`), over OpenRouter unless
`services/llm/direct_routes` puts routes before it. Before this wrapper there
was no retry anywhere on the model call: one upstream blip — 2026-09-19 13:06Z,
OpenRouter/xAI "The model is currently at capacity" arriving as a generic
``litellm.APIError`` — failed the whole agent run.

Why not litellm's own ``num_retries``: it retries every exception (400s and
auth errors included), ``constant_retry`` waits nothing between attempts, and
it is set through the global ``litellm.num_retries``.

A call walks a chain of routes, each tried only while nothing has been yielded:

0. the chat agent model (Gemini 4 Hydrogen) first on the direct Gemini API when its key is
   set (`gemini_direct`): any error there sends the call on to its OpenRouter
   route at once, with no same-route retry; a 402 keeps every call off it for a cooldown;
1. a model built with ``openrouter_twin`` (`direct_routes.claude_model`) — the same
   model with each of `direct_routes.keys` in turn. A key's refusal goes to
   `direct_routes.key_refused` and the next key is tried; a request the provider
   refuses (404/413: another key would be refused the same) skips the remaining keys; a
   refusal it records steps on to the next key, and the later key that answers is told
   (`direct_routes.another_key_answered`); any other error steps on to the next key.
   When every key of the call refused, the call hands the refusals to
   `direct_routes.every_key_refused` on its way to the twin; with no key, the chain
   starts at the twin. Then its OpenRouter twin; any other model — itself;
2. then, only when the last route failed transiently, each enabled strong
   backup once (``model_config.failover_models``).

The rules:

* a response already yielded is never replayed — the error is re-raised;
* only the first route past the direct one gets one same-route retry after ~2 s on a
  transient error;
* test the non-retryable set FIRST: several litellm classes subclass openai's
  ``APIError``, so an ``isinstance`` check on the transient side alone would
  retry a 400 or an auth failure;
* every step down is a WARNING — ``app.agents`` is not in the product analytics warning
  whitelist, so an absorbed blip creates no error-tracking issue, while the
  final failure still reaches it through the existing error path;
* each yielded response carries the route that answered and its key id in
  ``custom_metadata`` (``llm_route``, ``llm_key``) — tracking reads the provider
  from it — why the direct route did not answer (``llm_fallback``), and the call's own duration (``llm_latency_ms``: from this call's
  start, retries and failover included, to the response; ``llm_route_latency_ms``:
  the answering route's attempt alone). Measured here, per call, so a tool, a
  graph node or a parallel sibling between two model calls never counts;
* an ``output_schema`` request goes in the route's own form (`direct_routes.structured_route`;
  as it is on OpenRouter), in parts merged into one answer where that form says so;
* an OpenRouter route the server key's own spend limit refuses (and every one after, while it
  holds) runs on its stand-in where there is one (`_dev_route`, `services/llm/openrouter_standin`);
* every OpenRouter call made inside a chat turn carries the turn's ADK session id as
  OpenRouter's ``session_id`` (`llm_routes.openrouter_session`, `_with_session`): its sticky routing
  sends the calls of one chat to the same provider endpoint, whose cache then holds their
  shared prefix (Hydrogen first calls cached 0/5 without it, 4/10 with it).

``Exception`` only is caught: ``asyncio.CancelledError`` and ``SystemExit``
are ``BaseException`` and pass straight through.
"""

import asyncio
import logging
import random
import time
from datetime import datetime, timezone
from typing import Any, AsyncGenerator, Optional

from google.adk.models.lite_llm import LiteLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from pydantic import PrivateAttr

from app.agents import gemini_direct
from app.services.llm import direct_routes, local_ai, openrouter_standin
from app.agents.llm_routes import (
    _dev_route,
    _generate,
    _on_openrouter,
    _Route,
    _with_session,
)

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 2
BACKOFF_SECONDS = (2.0,)
JITTER_SECONDS = 0.5

# Upstream statuses that mean "try again shortly".
TRANSIENT_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504, 529})
# Statuses that never get better on a retry. 402 is named by the incident
# brief; 400/401/403/404 are the status twins of the non-retryable classes, so
# a generic `APIError` carrying one of them (an OpenRouter in-body error) is
# not retried either — assumption, reported with the change.
NON_RETRYABLE_STATUS_CODES = frozenset({400, 401, 402, 403, 404})

# `custom_metadata` keys of a yielded response: the litellm route that answered
# ("openrouter/…") and a keyed route's key id (`direct_routes.keys`).
ROUTE_METADATA_KEY = "llm_route"
KEY_METADATA_KEY = "llm_key"
# Milliseconds from the start of this model call (retries and failover included)
# to the yielded response, and from the start of the answering route's attempt.
LATENCY_METADATA_KEY = "llm_latency_ms"
ROUTE_LATENCY_METADATA_KEY = "llm_route_latency_ms"

# Indirection so tests can patch the wait without touching the global asyncio.
_sleep = asyncio.sleep


def _status_code(exc: BaseException):
    status = getattr(exc, "status_code", None)
    return status if isinstance(status, int) else None


def is_transient_llm_error(exc: BaseException) -> bool:
    """True when ``exc`` is worth another attempt of the same request."""
    # Lazy: litellm is ~7 s of import; the same pattern as
    # `AgentError.from_exception` in app/services/agent_runner.py.
    try:
        from litellm import exceptions as lite
    except ImportError:  # pragma: no cover - litellm is a hard dependency
        return False

    status = _status_code(exc)

    # Non-retryable first. BadRequestError covers ContextWindowExceededError,
    # ContentPolicyViolationError and UnsupportedParamsError (its subclasses).
    if isinstance(
        exc,
        (
            lite.BadRequestError,
            lite.AuthenticationError,
            lite.PermissionDeniedError,
            lite.NotFoundError,
            lite.BudgetExceededError,
        ),
    ):
        return False
    if status in NON_RETRYABLE_STATUS_CODES:
        return False

    if isinstance(
        exc,
        (
            lite.RateLimitError,
            lite.ServiceUnavailableError,
            lite.InternalServerError,
            lite.APIConnectionError,
            lite.Timeout,
            # Generic litellm APIError: how OpenRouter's in-body upstream
            # errors ("at capacity") arrive. Nothing in litellm 1.92
            # subclasses it, so this matches only the generic class.
            lite.APIError,
        ),
    ):
        return True
    return status in TRANSIENT_STATUS_CODES


def _short(exc: BaseException, limit: int = 200) -> str:
    text = " ".join(str(exc).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _stamp(
    response: Any, route: _Route, call_start: float, route_start: float, fallback: Optional[str] = None,
) -> Any:
    """Record on the response which route (and key) answered, why the direct route did not
    (``fallback``), and how long the call took (``time.monotonic()`` starts of the call and of
    the route attempt)."""
    if isinstance(response, LlmResponse):
        now = time.monotonic()
        meta = dict(response.custom_metadata or {})
        meta[ROUTE_METADATA_KEY] = route.model
        if route.key_id:
            meta[KEY_METADATA_KEY] = route.key_id
        if fallback:
            meta[gemini_direct.FALLBACK_METADATA_KEY] = fallback
        meta[LATENCY_METADATA_KEY] = round((now - call_start) * 1000, 1)
        meta[ROUTE_LATENCY_METADATA_KEY] = round((now - route_start) * 1000, 1)
        response.custom_metadata = meta
    return response


class RetryingLiteLlm(LiteLlm):
    """``LiteLlm`` whose model call is retried, key-chained and failed over."""

    # (model, kwargs) of the route after the last key, through OpenRouter; set only on a
    # model with routes before OpenRouter (`direct_routes.claude_model`).
    _openrouter_twin: Optional[tuple[str, dict]] = PrivateAttr(default=None)
    # False: a model that must answer itself or fail — no backup row after its retry
    # (`model_config.chat_agent_model`).
    _failover_enabled: bool = PrivateAttr(default=True)
    # The direct Gemini route tried before this model's own (`gemini_direct`); set only
    # on the chat agent model with a Gemini key (`fast_models.chat_agent_model`).
    _direct: Optional[gemini_direct.DirectGemini] = PrivateAttr(default=None)
    # A local run on a subscription (`services/llm/local_ai`): the tier its calls take there
    # (writing | chat | fast, set where each agent is built) and the engine a model built for a
    # slug pins (a provider, or local_ai.API for an API model named); None follows the turn's.
    _tier: Optional[str] = PrivateAttr(default=None)
    _engine: Optional[str] = PrivateAttr(default=None)
    # The bridge's writer a subscription row's model pins (Sonnet, Astra; None, the provider's own).
    _writer: Optional[str] = PrivateAttr(default=None)

    def __init__(
        self,
        model: str,
        *,
        openrouter_twin: Optional[tuple[str, dict]] = None,
        failover: bool = True,
        direct: Optional[gemini_direct.DirectGemini] = None,
        tier: Optional[str] = None,
        engine: Optional[str] = None,
        writer: Optional[str] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(model=model, **kwargs)
        self._openrouter_twin = openrouter_twin
        self._failover_enabled = failover
        self._direct = direct
        self._tier = tier
        self._engine = engine
        self._writer = writer

    @property
    def tier(self) -> Optional[str]:
        return self._tier

    @property
    def engine(self) -> Optional[str]:
        return self._engine

    def _effort(self) -> Optional[str]:
        """This model's reasoning effort, as its routes send it (for the subscription's own)."""
        args = self._additional_args or {}
        reasoning = (args.get("extra_body") or {}).get("reasoning")
        return args.get("reasoning_effort") or (reasoning.get("effort") if isinstance(reasoning, dict) else None)

    def routes(self) -> list[_Route]:
        """This model's routes for one call, in the order they are tried."""
        if self._openrouter_twin is None:
            return [_Route(self, self.model)]
        base = {k: v for k, v in self._additional_args.items() if k != "api_key"}
        routes = [
            _Route(LiteLlm(self.model, **base, api_key=key.value), self.model, key.id)
            for key in direct_routes.keys()
        ]
        twin_model, twin_args = self._openrouter_twin
        routes.append(_Route(LiteLlm(twin_model, **twin_args), twin_model))
        return routes

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        call_start = time.monotonic()
        # A local run on a subscription: the bridge answers, with no retry and no API after it.
        if (engine := await local_ai.engine_for_call(self._engine)) is not None:
            route = _Route(self, f"{local_ai.ROUTE_PREFIX}{engine}")
            # A subscription row's model writes with its own writer; any other with the turn's row's.
            writer = self._writer if self._engine == engine else local_ai.call_writer(engine)
            async for response in local_ai.generate(llm_request, engine, self._tier or "chat", stream, self._effort(),
                                                    writer=writer):
                yield _stamp(response, route, call_start, call_start) if not response.partial else response
            return
        # ADK uses llm_request.model when present, even if it differs from
        # self.model. This is also the identity we must exclude from backups.
        primary_model = llm_request.model or self.model
        routes = self.routes()
        if self._openrouter_twin is None:
            # A plain model: ADK's own request model wins, as it always did.
            routes = [_Route(self, primary_model)]
        last_error: Optional[Exception] = None
        last_transient = False
        started_at = datetime.now(timezone.utc)
        key_refusals: list = []  # each tried key's refusal (`direct_routes.key_refused`)
        fallback: Optional[str] = None  # why the direct route did not answer this call
        if self._direct is not None and primary_model == self.model:
            if gemini_direct.spent():
                fallback = gemini_direct.COOLDOWN_REASON
            else:
                route = _Route(self._direct.llm, gemini_direct.DIRECT_ROUTE)
                route_start = time.monotonic()
                yielded = False
                try:
                    async for response in _generate(route, self._direct.request(llm_request), stream):
                        yielded = True
                        yield _stamp(response, route, call_start, route_start)
                    return
                except Exception as exc:
                    if yielded:
                        raise
                    fallback = gemini_direct.fallback_reason(exc)
                    if fallback == gemini_direct.SPENT_REASON:
                        gemini_direct.mark_spent(exc)
                    logger.warning(
                        "[LLM_ROUTE] model=%s direct Gemini failed with %s: %s — openrouter",
                        route.model, fallback, _short(exc),
                    )
        index = 0
        while index < len(routes):
            route = direct_routes.structured_route(_dev_route(routes[index]), llm_request)
            request = _with_session(route, (
                llm_request
                if route.model == primary_model
                else llm_request.model_copy(update={"model": route.model})
            ))
            attempts = MAX_ATTEMPTS if index == 0 else 1
            attempt = 1
            next_index = index + 1
            while True:
                yielded = False
                route_start = time.monotonic()
                try:
                    async for response in _generate(route, request, stream):
                        yielded = True
                        yield _stamp(response, route, call_start, route_start, fallback)
                    if route.key_id is not None and key_refusals:
                        await asyncio.to_thread(direct_routes.another_key_answered, key_refusals, started_at)
                    return
                except Exception as exc:
                    if yielded:
                        raise
                    if _on_openrouter(route) and (
                        instead := openrouter_standin.route_instead(route, refusal=exc)
                    ) is not None:
                        # The server's OpenRouter key is over its own limit: the same call on
                        # its stand-in, now and while the limit holds.
                        route = instead
                        request = llm_request.model_copy(update={"model": route.model})
                        continue
                    last_error = exc
                    last_transient = is_transient_llm_error(exc)
                    if route.key_id is not None:
                        refusal = await asyncio.to_thread(direct_routes.key_refused, route, exc, started_at)
                        if refusal is not None:
                            key_refusals.append(refusal)
                        next_index = self._after_key_error(routes, index, route, exc, refusal)
                        if next_index is None and last_transient and attempt < attempts:
                            await self._wait_and_log(route.model, attempt, attempts, exc)
                            attempt += 1
                            continue
                        if next_index is None:
                            next_index = index + 1
                            logger.warning(
                                "[LLM_KEY] model=%s key=%s failed with %s: %s — next route %s",
                                route.model, route.key_id, type(exc).__name__, _short(exc),
                                routes[next_index].model,
                            )
                        break
                    if not last_transient:
                        raise
                    if attempt < attempts:
                        await self._wait_and_log(route.model, attempt, attempts, exc)
                        attempt += 1
                        continue
                    if next_index < len(routes):
                        logger.warning(
                            "[LLM_ROUTE] model=%s failed transiently with %s: %s — next route %s",
                            route.model, type(exc).__name__, _short(exc),
                            routes[next_index].model,
                        )
                    break
            if route.key_id is not None and next_index < len(routes) and routes[next_index].key_id is None:
                await direct_routes.every_key_refused(routes, key_refusals, started_at)
            index = next_index

        assert last_error is not None
        if not last_transient or not self._failover_enabled:
            raise last_error
        async for response in self._failover(
            llm_request, primary_model, last_error, stream, call_start
        ):
            yield response

    def _after_key_error(
        self,
        routes: list[_Route],
        index: int,
        route: _Route,
        exc: Exception,
        refusal,
    ) -> Optional[int]:
        """Where a keyed route's failure sends the call next.

        A key's refusal (``refusal``, recorded by `direct_routes.key_refused`) tries the
        next route at once; a refused request skips the remaining keys (another key is refused
        the same). None: not decided here — a transient error may retry the same key
        first.
        """
        from app.agents.shared.provider_error import is_request_fault

        if refusal is not None:
            logger.warning(
                "[LLM_KEY] model=%s key=%s refused (%s, %s) — next route %s",
                route.model, route.key_id, refusal.kind, refusal.reason, routes[index + 1].model,
            )
            return index + 1
        if is_request_fault(exc):
            twin = len(routes) - 1
            logger.warning(
                "[LLM_KEY] model=%s key=%s refused the request with %s: %s — skipping to %s",
                route.model, route.key_id, type(exc).__name__, _short(exc),
                routes[twin].model,
            )
            return twin
        return None

    async def _wait_and_log(
        self, model: str, attempt: int, attempts: int, exc: Exception
    ) -> None:
        delay = BACKOFF_SECONDS[attempt - 1] + random.uniform(0, JITTER_SECONDS)
        logger.warning(
            "[LLM_RETRY] model=%s attempt %d/%d failed with %s: %s "
            "— retrying in %.1fs",
            model, attempt, attempts, type(exc).__name__, _short(exc), delay,
        )
        await _sleep(delay)

    async def _failover(
        self,
        llm_request: LlmRequest,
        primary_model: str,
        primary_error: Exception,
        stream: bool,
        call_start: float,
    ) -> AsyncGenerator[LlmResponse, None]:
        # Late import avoids a module cycle: model_config constructs this class.
        from app.agents.model_config import failover_models

        backups = failover_models(primary_model)
        if not backups:
            raise primary_error
        for backup in backups:
            yielded = False
            # A backup gets one attempt on its first route, never its own retry,
            # key chain or another nested failover.
            route = direct_routes.structured_route(
                _dev_route(
                    backup.routes()[0]
                    if isinstance(backup, RetryingLiteLlm)
                    else _Route(backup, backup.model)
                ),
                llm_request,
            )
            backup_request = _with_session(route, llm_request.model_copy(update={"model": route.model}))
            logger.warning(
                "[LLM_FAILOVER] primary=%s backup=%s after %d transient attempts",
                primary_model, route.model, MAX_ATTEMPTS,
            )
            route_start = time.monotonic()
            try:
                async for response in _generate(route, backup_request, stream):
                    yielded = True
                    yield _stamp(response, route, call_start, route_start)
                return
            except Exception as exc:
                if yielded or not is_transient_llm_error(exc):
                    raise
                logger.warning(
                    "[LLM_FAILOVER] backup=%s failed transiently: %s: %s",
                    route.model, type(exc).__name__, _short(exc),
                )
                primary_error = exc
        raise primary_error
