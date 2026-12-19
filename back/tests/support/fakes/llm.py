"""Fakes for the LLM seam (``get_llm_client()``, app/services/llm/client.py).

Two mechanisms, per ```` §0.5:

* **``FakeOpenRouterClient``** — a stand-in for
  :class:`app.services.llm.client.LLMClient` for everything that *calls*
  an LLM (analyzers, image prompts, the assistant).
  It mirrors ``complete()``'s real signature, hands back canned parsed payloads,
  and records every call so prompt-injection assertions are one-liners.
* **``mock_openrouter_chat()``** — a ``respx`` route on
  ``https://openrouter.ai/api/v1/chat/completions`` for the client's *own* tests,
  so real header/timeout/retry/status handling is exercised.

Nothing here sleeps and nothing here touches the network.

**The queue never falls back to a default.** When the scripted responses run out the
fake raises :class:`FakeLLMExhausted`, which derives from ``BaseException`` on
purpose: production code wraps LLM calls in ``except LLMError`` and even
``except Exception`` around an LLM call, so an
``Exception`` subclass would be swallowed and the test would pass on a fallback
path while claiming to test the happy one.

Usage::

    llm = FakeOpenRouterClient({"score": 80, "notes": []})
    out = await score_bio(llm, platform="x", bio="...", account_type="personal")
    assert llm.call_count == 1
    assert "founder" in llm.last_prompt

    # Blocks that run concurrently (asyncio.gather) have no stable order — key by purpose.
    llm = FakeOpenRouterClient(by_purpose={
        "analyzer_classifier": {"niche": "founder_builder"},
        "analyzer_bio": {"score": 80, "notes": []},
    })

    # Failure modes.
    llm = FakeOpenRouterClient(OpenRouterError("503"))     # raises on first call
    llm = FakeOpenRouterClient("I'm afraid I can't do that")  # non-dict payload
    llm = FakeOpenRouterClient(raises=OpenRouterError("503"))  # raises on *every* call

    # The client's own tests.
    def test_retries(respx_router, monkeypatch):
        delays = no_backoff(monkeypatch)
        route = mock_openrouter_chat(
            respx_router,
            openrouter_error_response(503),
            {"niche": "founder_builder"},
        )
        ...
        assert delays == [0]
        assert openrouter_sent_payloads(route)[0]["model"] == "google/gemma-4-31b-it"
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Mapping, Optional, Sequence, TypeAlias

import httpx
import respx

if TYPE_CHECKING:  # pragma: no cover - typing only
    import pytest

__all__ = [
    "DEFAULT_PATCH_TARGETS",
    "FakeLLMExhausted",
    "FakeOpenRouterClient",
    "LLMCall",
    "LLMResponse",
    "OPENROUTER_BASE_URL",
    "OPENROUTER_COMPLETIONS_URL",
    "install_fake_openrouter",
    "mock_openrouter_chat",
    "no_backoff",
    "openrouter_completion_body",
    "openrouter_error_response",
    "openrouter_response",
    "openrouter_sent_payloads",
]

# Keep in sync with ``settings.openrouter_base_url`` (app/config.py) and the default
# in ``ANALYZER_LLM_MODEL``. Duplicated so this module imports without touching app.*.
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENROUTER_COMPLETIONS_URL = f"{OPENROUTER_BASE_URL}/chat/completions"
DEFAULT_MODEL = "google/gemma-4-31b-it"

#: One scripted answer: the already-parsed payload ``complete()`` returns (dict / list /
#: str — the real client json-decodes the message content and falls back to the raw
#: string), **or** an exception (instance or class) to raise, **or** a callable taking
#: the :class:`LLMCall` and returning the payload.
LLMResponse: TypeAlias = Any


class FakeLLMExhausted(BaseException):
    """No scripted response left for a ``complete()`` call.

    Deliberately **not** an ``Exception``: callers of the LLM catch broadly, and a
    swallowed exhaustion error means a green test that never exercised the branch it
    names. Inheriting from ``BaseException`` makes it punch through those handlers.
    """


@dataclass(frozen=True)
class LLMCall:
    """One recorded ``complete()`` invocation, in the real signature's terms."""

    prompt: str
    purpose: str
    system: Optional[str] = None
    schema: Optional[dict[str, Any]] = None
    image_urls: tuple[str, ...] = ()
    max_tokens: int = 1024
    temperature: float = 0.0
    model: Optional[str] = None
    effort: Optional[str] = None
    timeout: Optional[float] = None
    thinking: bool = True


class FakeOpenRouterClient:
    """Scripted stand-in for ``OpenRouterClient`` — canned answers + a call spy.

    Responses are resolved in this order:

    1. ``raises=`` — every call raises it (a client that is down for the whole test);
    2. ``by_purpose[purpose]`` — reused for *each* call with that purpose, for code
       paths that fan out with ``asyncio.gather`` and have no deterministic order;
    3. the positional FIFO queue, in order;
    4. the last queue item again, but only with ``repeat_last=True``;
    5. otherwise :class:`FakeLLMExhausted`.
    """

    def __init__(
        self,
        *responses: LLMResponse,
        by_purpose: Optional[Mapping[str, LLMResponse]] = None,
        raises: Optional[BaseException | type[BaseException]] = None,
        repeat_last: bool = False,
        model: str = DEFAULT_MODEL,
    ) -> None:
        self._queue: list[LLMResponse] = list(responses)
        self._by_purpose: dict[str, LLMResponse] = dict(by_purpose or {})
        self._raises = raises
        self._repeat_last = repeat_last
        self._last: LLMResponse = None
        self._has_last = False
        self.model = model
        self.calls: list[LLMCall] = []

    # ── the seam ──────────────────────────────────────────────────────────
    async def complete(
        self,
        prompt: str,
        *,
        system: Optional[str] = None,
        schema: Optional[dict] = None,
        image_url: Optional[str] = None,
        image_urls: Optional[list[str]] = None,
        max_tokens: int = 1024,
        temperature: float = 0.0,
        purpose: str,
        model: Optional[str] = None,
        cache_system: bool = False,
        effort: Optional[str] = None,
        timeout: Optional[float] = None,
        thinking: bool = True,
    ) -> Any:
        """Same signature as the real client, including keyword-only ``purpose``."""
        urls: list[str] = []
        if image_url:
            urls.append(image_url)
        if image_urls:
            urls.extend(image_urls)

        call = LLMCall(
            prompt=prompt,
            purpose=purpose,
            system=system,
            schema=schema,
            image_urls=tuple(urls),
            max_tokens=max_tokens,
            temperature=temperature,
            model=model,
            effort=effort,
            timeout=timeout,
            thinking=thinking,
        )
        self.calls.append(call)
        return self._resolve(call)

    async def complete_result(self, prompt: str, **kwargs: Any) -> Any:
        """``complete()`` wrapped as an ``LLMResult`` (provider ``fake``, zero usage)."""
        from app.services.llm.base import LLMResult

        content = await self.complete(prompt, **kwargs)
        if content is None:
            text = ""
        else:
            text = content if isinstance(content, str) else json.dumps(content)
        return LLMResult(
            content=content,
            text=text,
            provider="fake",
            key_id=None,
            model=kwargs.get("model") or self.model,
            prompt_tokens=0,
            completion_tokens=0,
            cached_tokens=0,
            cost_usd=None,
            latency_ms=0,
        )

    # ── scripting ─────────────────────────────────────────────────────────
    def queue(self, *responses: LLMResponse) -> FakeOpenRouterClient:
        """Append to the FIFO queue. Returns self so it chains."""
        self._queue.extend(responses)
        return self

    def set_purpose(self, purpose: str, response: LLMResponse) -> FakeOpenRouterClient:
        """Bind (or rebind) the answer for one ``purpose``. Returns self so it chains."""
        self._by_purpose[purpose] = response
        return self

    def reset(self) -> None:
        """Drop recorded calls. Scripted responses are left as-is."""
        self.calls.clear()

    # ── spy ───────────────────────────────────────────────────────────────
    @property
    def called(self) -> bool:
        return bool(self.calls)

    @property
    def call_count(self) -> int:
        return len(self.calls)

    @property
    def prompts(self) -> list[str]:
        return [c.prompt for c in self.calls]

    @property
    def purposes(self) -> list[str]:
        return [c.purpose for c in self.calls]

    @property
    def last_call(self) -> LLMCall:
        if not self.calls:
            raise AssertionError("FakeOpenRouterClient.complete() was never called")
        return self.calls[-1]

    @property
    def last_prompt(self) -> str:
        return self.last_call.prompt

    @property
    def last_system(self) -> Optional[str]:
        """The last call's ``system`` prompt.

        Separate from ``last_prompt`` because several blocks put their
        platform-specific rules in the system prompt and the user prompt carries only
        the corpus — asserting cross-platform copy leakage needs both.
        """
        return self.last_call.system

    @property
    def last_schema(self) -> Optional[dict[str, Any]]:
        return self.last_call.schema

    def calls_for(self, purpose: str) -> list[LLMCall]:
        return [c for c in self.calls if c.purpose == purpose]

    def prompt_for(self, purpose: str) -> str:
        """The single prompt sent for ``purpose``. Fails loudly on 0 or >1 matches."""
        matches = self.calls_for(purpose)
        if len(matches) != 1:
            raise AssertionError(
                f"expected exactly 1 call for purpose {purpose!r}, got {len(matches)} "
                f"(purposes seen: {self.purposes})"
            )
        return matches[0].prompt

    # ── internals ─────────────────────────────────────────────────────────
    def _resolve(self, call: LLMCall) -> Any:
        if self._raises is not None:
            return self._deliver(self._raises, call)
        if call.purpose in self._by_purpose:
            return self._deliver(self._by_purpose[call.purpose], call)
        if self._queue:
            item = self._queue.pop(0)
            self._last = item
            self._has_last = True
            return self._deliver(item, call)
        if self._repeat_last and self._has_last:
            return self._deliver(self._last, call)
        raise FakeLLMExhausted(
            f"FakeOpenRouterClient ran out of responses on call #{self.call_count} "
            f"(purpose={call.purpose!r}). Purposes so far: {self.purposes}. "
            "Queue another response, pass by_purpose=..., or repeat_last=True — "
            "the fake never invents a default."
        )

    @staticmethod
    def _deliver(item: LLMResponse, call: LLMCall) -> Any:
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, type) and issubclass(item, BaseException):
            raise item()
        if callable(item):
            return item(call)
        return item


DEFAULT_PATCH_TARGETS: tuple[str, ...] = (
    "app.services.llm.client.get_llm_client",
    "app.services.llm.get_llm_client",
)


def install_fake_openrouter(
    monkeypatch: pytest.MonkeyPatch,
    client: Optional[FakeOpenRouterClient] = None,
    *,
    targets: Sequence[str] = (),
) -> FakeOpenRouterClient:
    """Make ``get_llm_client()`` hand back ``client`` and return it.

    Every consumer does ``from app.services.llm import get_llm_client`` at
    module level, so the name lives in *their* namespace too — pass those dotted
    paths in ``targets``, e.g.
    ``targets=("app.services.<module>.get_llm_client",)``.
    ``monkeypatch.setattr`` raises on a path that does not exist, so a moved import
    fails the test instead of silently going to the real API (which the autouse
    ``_no_unmocked_http`` respx guard would then reject anyway).
    """
    client = client or FakeOpenRouterClient()
    for target in (*DEFAULT_PATCH_TARGETS, *targets):
        monkeypatch.setattr(target, lambda _c=client: _c)
    return client


def no_backoff(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Make the real client's retry backoff instant; return the recorded attempts.

    ``OpenRouterClient._backoff`` sleeps ``0.5 * 2**attempt`` seconds, so an
    unpatched retry test burns ~1.5 s of wall clock. Assert the *schedule*
    (``assert attempts == [0, 1]``) instead of waiting for it.
    """
    from app.services.llm.openrouter import OpenRouterClient

    attempts: list[int] = []

    async def _record(self: OpenRouterClient, attempt: int) -> None:
        attempts.append(attempt)

    monkeypatch.setattr(OpenRouterClient, "_backoff", _record)
    return attempts


# ──────────────────────────────────────────────────────────────────────────
# respx — for the client's own tests
# ──────────────────────────────────────────────────────────────────────────
def openrouter_completion_body(
    content: Any,
    *,
    model: str = DEFAULT_MODEL,
    prompt_tokens: int = 100,
    completion_tokens: int = 20,
    finish_reason: str = "stop",
) -> dict[str, Any]:
    """An OpenRouter 200 body. ``content`` is json-dumped unless it is already a
    string; pass ``None`` for the empty-content case the client rejects."""
    if content is None or isinstance(content, str):
        text = content
    else:
        text = json.dumps(content)
    return {
        "id": "gen-fake-0000000000",
        "model": model,
        "object": "chat.completion",
        "choices": [
            {
                "index": 0,
                "finish_reason": finish_reason,
                "message": {"role": "assistant", "content": text},
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


def openrouter_response(
    content: Any,
    *,
    status_code: int = 200,
    model: str = DEFAULT_MODEL,
    prompt_tokens: int = 100,
    completion_tokens: int = 20,
    finish_reason: str = "stop",
) -> httpx.Response:
    """A 200 ``httpx.Response`` wrapping ``content`` as the assistant message."""
    return httpx.Response(
        status_code,
        json=openrouter_completion_body(
            content,
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            finish_reason=finish_reason,
        ),
    )


def openrouter_error_response(
    status_code: int = 500,
    *,
    message: str = "upstream error",
    provider_name: Optional[str] = None,
    code: Optional[int] = None,
) -> httpx.Response:
    """An OpenRouter-wrapped error body.

    ``provider_name`` (e.g. ``"Google AI Studio"``) populates
    ``error.metadata.provider_name``, which is what ``_failed_provider()`` reads to
    retry with that provider excluded — the only way to exercise that branch.
    """
    error: dict[str, Any] = {"message": message, "code": code if code is not None else status_code}
    if provider_name:
        error["metadata"] = {"provider_name": provider_name}
    return httpx.Response(status_code, json={"error": error})


def _clone(resp: httpx.Response) -> httpx.Response:
    """Fresh Response per delivery — an httpx stream can only be consumed once, so a
    repeated or reused scripted response must not be handed out twice."""
    return httpx.Response(resp.status_code, headers=resp.headers, content=resp.content)


def mock_openrouter_chat(
    router: respx.Router,
    *responses: httpx.Response | Any,
    base_url: str = OPENROUTER_BASE_URL,
    repeat_last: bool = False,
    name: str = "openrouter_chat",
) -> respx.Route:
    """Route ``POST {base_url}/chat/completions`` to a scripted list of responses.

    Each item is either an ``httpx.Response`` (use
    :func:`openrouter_error_response` / :func:`openrouter_response`), an
    ``httpx.HTTPError`` **instance** to raise as a transport failure, or any other
    value — which is wrapped as a 200 completion whose message content is that value.

    Like the client fake, running out raises :class:`FakeLLMExhausted` rather than
    replaying the last response; pass ``repeat_last=True`` to opt into replay.
    Assert on ``route.call_count`` / :func:`openrouter_sent_payloads`.
    """
    script: list[httpx.Response | BaseException] = [
        r if isinstance(r, (httpx.Response, BaseException)) else openrouter_response(r)
        for r in responses
    ]
    remaining = list(script)

    def _next(request: httpx.Request) -> httpx.Response:
        if remaining:
            item = remaining.pop(0)
        elif repeat_last and script:
            item = script[-1]
        else:
            raise FakeLLMExhausted(
                f"mock_openrouter_chat ran out of responses after {len(script)} "
                f"call(s) to {request.url}. Script another response or pass "
                "repeat_last=True."
            )
        if isinstance(item, BaseException):
            raise item
        return _clone(item)

    url = f"{base_url.rstrip('/')}/chat/completions"
    return router.post(url, name=name).mock(side_effect=_next)


def openrouter_sent_payloads(route: respx.Route) -> list[dict[str, Any]]:
    """The JSON bodies the client actually posted, in order — for asserting the
    model slug, ``response_format``, image parts and the ``provider.ignore`` retry."""
    return [json.loads(call.request.content) for call in route.calls]
