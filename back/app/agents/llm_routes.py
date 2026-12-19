"""One model call's routes and what each sends: the route record (`_Route`), the OpenRouter
session id, and the server's own access to OpenRouter. Split out of ``retrying_llm`` at its
seam (the direct Gemini route grew it past the file cap); ``retrying_llm`` walks
the chain, this module says what one step of it sends. Its module docstring holds the rules
both follow. A keyed route's own form and records are `services/llm/direct_routes`'; a stand-in
for OpenRouter is `services/llm/openrouter_standin`'s.
"""

import contextlib
import contextvars
import logging
from dataclasses import dataclass
from typing import AsyncGenerator, Optional

from google.adk.models.base_llm import BaseLlm
from google.adk.models.lite_llm import LiteLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse

logger = logging.getLogger(__name__)


#: The chat turn's ADK session id while a turn runs (`openrouter_session`), else None.
_TURN_SESSION: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("openrouter_session", default=None)


@contextlib.contextmanager
def openrouter_session(session_id: Optional[str]):
    """Every OpenRouter call inside it carries ``session_id`` (module docstring)."""
    token = _TURN_SESSION.set(str(session_id) if session_id else None)
    try:
        yield
    finally:
        _TURN_SESSION.reset(token)


@dataclass(frozen=True)
class _Route:
    llm: BaseLlm  # a LiteLlm; the direct Gemini route's ADK ``Gemini`` (`gemini_direct`)
    model: str
    key_id: Optional[str] = None  # set on a keyed route only (`direct_routes.keys`)
    # A request answered in several, one model per part, sent at once and merged
    # (`direct_routes.answer_in_parts`); () for one request.
    parts: tuple[LiteLlm, ...] = ()
    schema: Optional[dict] = None


async def _generate(route: _Route, request: LlmRequest, stream: bool) -> AsyncGenerator[LlmResponse, None]:
    """``route``'s answer: its model's, or its parts' merged (`direct_routes.answer_in_parts`).
    A LiteLlm route is called as a plain LiteLlm (the route may be the `RetryingLiteLlm` itself);
    any other model (the direct Gemini route) through its own ``generate_content_async``."""
    if not isinstance(route.llm, LiteLlm):
        async for response in route.llm.generate_content_async(request, stream=stream):
            yield response
        return
    if not route.parts:
        async for response in LiteLlm.generate_content_async(route.llm, request, stream=stream):
            yield response
        return
    from app.services.llm import direct_routes

    yield await direct_routes.answer_in_parts(route, request)


_OPENROUTER_PREFIX = "openrouter/"


def _on_openrouter(route: _Route) -> bool:
    return route.key_id is None and route.model.startswith(_OPENROUTER_PREFIX)


def _with_session(route: _Route, request: LlmRequest) -> LlmRequest:
    """``request`` carrying the turn's session id in its body on an OpenRouter route (module docstring); else as
    it is. ADK sends ``http_options.extra_body`` as the whole body extra, so the route's own (its reasoning
    effort) is merged in; the request is copied, the caller's left as it was."""
    session = _TURN_SESSION.get()
    if not session or not _on_openrouter(route):
        return request
    from google.genai import types

    config = request.config or types.GenerateContentConfig()
    options = config.http_options or types.HttpOptions()
    extra = {**(route.llm._additional_args.get("extra_body") or {}), **(options.extra_body or {}),
             "session_id": session}
    options = options.model_copy(update={"extra_body": extra})
    return request.model_copy(update={"config": config.model_copy(update={"http_options": options})})


#: The server log's line for a call with no AI key; the person reads `ai_down.CHAT`.
NO_AI_KEY = ("No AI key is configured: set OPENROUTER_API_KEY in .env (or link the owner's account to Postory Cloud "
             "under Settings → Postory Cloud) and restart.")


def _dev_route(route: _Route) -> _Route:
    """``route`` itself; its stand-in while the server's OpenRouter key is over its own limit
    (`openrouter_standin.route_instead`); its call through the owner's Postory Cloud
    account on a server with no OpenRouter key of its own (`services/ai_access`). A production server
    with neither is refused here, before the person's words go out to OpenRouter with no key."""
    from app.config import settings
    from app.services import ai_access
    from app.services.llm import openrouter_standin
    from app.services.llm.base import LLMNotConfiguredError

    if not _on_openrouter(route):
        return route
    if (instead := openrouter_standin.route_instead(route)) is not None:
        return instead
    access = ai_access.openrouter()
    if access is None and settings.environment.strip().lower() in {"production", "prod"}:
        raise LLMNotConfiguredError(NO_AI_KEY)
    if access is None or not access.cloud:
        return route
    args = {**route.llm._additional_args, "api_key": access.key, "api_base": access.url}
    return _Route(LiteLlm(route.model, **args), route.model)
