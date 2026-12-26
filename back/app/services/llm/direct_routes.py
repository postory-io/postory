"""The routes a Claude model may take before OpenRouter, and what they decide: none in this edition.

Every model runs on OpenRouter here, Claude as any other: a Claude row as
``openrouter/anthropic/<api_name>`` (`model_config.claude_model`), a single call to a native
Claude id (``claude-haiku-5-5``) as its OpenRouter id (`openrouter.openrouter_claude_id`). A
module of this path may put a provider's own API before OpenRouter for Claude — keys tried in
turn, each refusal recorded, a structured-output form of its own, a client to warm — and every
hook below answers for a server with none of that.
"""

from __future__ import annotations

from typing import Optional

#: The ``ai_models.provider`` of a Claude row.
CLAUDE_PROVIDER = "anthropic"
#: Catalogue rows, besides the chat default's second choice, that only the system puts in a session
#: (`chat_default.SYSTEM_SLUGS`).
SYSTEM_SLUGS: tuple[str, ...] = ()
#: Modules a server imports before it serves, so its first call does not pay their import.
PRELOAD_MODULES: tuple[str, ...] = ()


def keys() -> list:
    """The keys a Claude model's routes try before OpenRouter, in order (each with ``id`` and ``value``)."""
    return []


def claude_available() -> bool:
    """Whether a Claude row serves calls now: through OpenRouter, always."""
    return True


def first_route(provider: str, api_name: str) -> Optional[str]:
    """The litellm id a catalogue row is called by before OpenRouter; None: OpenRouter first."""
    return None


def claude_model(api_name: str, effort: Optional[str], **options):
    """A Claude model whose routes start before OpenRouter; None: the plain OpenRouter row
    (`model_config.claude_model`, which passes ``user_picked``, ``cache_ttl``, ``timeout``, ``tier``, ``cls``,
    ``failover``, ``same_twin``)."""
    return None


class ClaudeRoutes:
    """What `client.LLMClient` runs a single Claude call on: OpenRouter."""

    async def _claude(
        self, *, prompt, system, schema, urls, max_tokens, temperature, purpose, model,
        cache_system, effort, timeout, thinking=True,
    ):
        """Claude through OpenRouter at the call's effort. Its thinking counts toward the cap there
        and cannot be turned off, so the cap always has room for it (`client.anthropic_max_tokens`)."""
        from app.services.llm.client import anthropic_max_tokens
        from app.services.llm.openrouter import openrouter_claude_id

        return await self._openrouter_call(
            prompt=prompt, system=system, schema=schema, urls=urls,
            max_tokens=anthropic_max_tokens(purpose, max_tokens, effort),
            temperature=temperature, purpose=purpose, model=openrouter_claude_id(model),
            cache_system=cache_system, effort=effort, timeout=timeout,
        )

    async def aclose(self) -> None:
        """Close what this client opened for its calls: nothing here (OpenRouter opens one per call)."""


def structured_route(route, llm_request):
    """``route`` as it answers a request with an ``output_schema``: as it is."""
    return route


async def answer_in_parts(route, request):
    """The merged answer of a route sent in several requests (`structured_route`): none is here."""
    raise NotImplementedError("no route answers in parts in this edition")


def key_refused(route, exc, started_at):
    """A keyed route's refusal, recorded; None: nothing to record."""
    return None


def another_key_answered(refusals: list, started_at) -> None:
    """A later key answered the request earlier keys refused."""


async def every_key_refused(routes: list, refusals: list, started_at) -> None:
    """Every key of a call refused, on the call's way to its OpenRouter route."""


def warm_up() -> None:
    """What a turn worker reads before it serves, beside its own warm-up: nothing here."""
