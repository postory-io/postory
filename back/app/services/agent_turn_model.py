"""The catalogue model that answered a chat turn, written back as the session's model.

The composer's chip names the session's model ("always the model that
actually answers"). A turn can be answered by another one than it started on: a model's
last route may be another model's (`direct_routes.claude_model`), and a model whose
routes all fail transiently fails over to a backup row (`retrying_llm`). Each
response carries the route that answered (``custom_metadata.llm_route``, stamped by
`RetryingLiteLlm`); this reads it on the agents built on the turn's model — the ones
that talk to the user (`TALKING_AUTHORS`) and its writers, never the routers or planners,
which run system models by design — and maps the last one to its enabled ``ai_models`` row.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from app.agents.retrying_llm import ROUTE_METADATA_KEY

logger = logging.getLogger(__name__)

#: The agents that answer the user, on the turn's model (`model_config.chat_model_for`): v2's chat_agent,
#: the Post assistant and studio_reply.
TALKING_AUTHORS = frozenset({"chat_agent", "consultant", "studio_reply"})


class AnsweringModel:
    """Follows one turn's events; ``state_update`` is the session ``models`` value to
    write at its end, or None when the session's own model answered."""

    def __init__(self, session_slug: Optional[str]) -> None:
        self.session_slug = session_slug
        self.last_route: Optional[str] = None
        self._authors: set[str] = set()
        if session_slug:
            # Lazy: the graph imports app.services helpers (agent_runner's own note).
            from app.agents.graph.pipeline.writers import _writer_name

            self._authors = {_writer_name(session_slug), *TALKING_AUTHORS}

    def observe(self, event: Any) -> None:
        if event.author not in self._authors:
            return
        route = (getattr(event, "custom_metadata", None) or {}).get(ROUTE_METADATA_KEY)
        if isinstance(route, str) and route:
            self.last_route = route

    def state_update(self, current: Any) -> Optional[dict]:
        """``{slug, name, picked: False}`` of the row that answered last, when it is not
        the session's own model (its OpenRouter id is the same model)."""
        if not self.session_slug or not self.last_route:
            return None
        slug = answered_slug(self.last_route, self.session_slug)
        if slug is None:
            logger.warning(
                "[RUNNER] answering route %s maps to no enabled model; session model %s kept",
                self.last_route, self.session_slug,
            )
            return None
        if slug == self.session_slug or (isinstance(current, dict) and current.get("slug") == slug):
            return None
        from app.agents import model_config

        config = (model_config.model_configs_snapshot() or {}).get(slug) or {}
        logger.info(
            "[RUNNER] turn answered by %s (route %s), not the session's %s",
            slug, self.last_route, self.session_slug,
        )
        return {"slug": slug, "name": config.get("name") or slug, "picked": False}


def answered_slug(route: Optional[str], asked: Optional[str]) -> Optional[str]:
    """The enabled ``ai_models`` row a response's ``llm_route`` belongs to: ``asked``
    when the route is one of its own (its keys, its OpenRouter id), else the row
    whose routes hold it (another model's last route, a failover
    backup); None when no row does, or with no route (a stub, a cached reply)."""
    if not route:
        return None
    from app.agents import model_config
    from app.services.llm import local_ai, openrouter_limit

    if route.startswith(local_ai.ROUTE_PREFIX):
        # A local provider's row (a subscription's, an Ollama model's) is no catalogue row: its route names the
        # provider, which answered for the row asked.
        return asked if local_ai.PROVIDER_OF.get(asked or "") == route[len(local_ai.ROUTE_PREFIX):] else None

    if route.startswith(openrouter_limit.OPENAI_PREFIX):
        # A stand-in's OpenAI route (`openrouter_standin`) stands for the same model on OpenRouter.
        route = openrouter_limit.OPENROUTER_PREFIX + route

    configs = model_config.model_configs_snapshot() or {}
    own = configs.get(asked) if asked else None
    if own and route in model_config._route_ids(own["provider"], own["api_name"]):
        return asked
    for slug, config in configs.items():
        if route in model_config._route_ids(config["provider"], config["api_name"]):
            return slug
    return None
