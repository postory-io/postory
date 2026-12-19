"""Model-registry pinning for the graph agent-wiring tests.

``app.agents.model_config`` lazily loads the ``ai_models`` table into a *module
level* cache the first time any agent factory asks for a model. That makes every
"build an agent" unit test implicitly DB-backed and implicitly coupled to
whatever rows the environment happens to have.

``seed_model_configs`` replaces that cache with a synthetic registry for the
duration of one test **and** makes the DB loader raise, so a code path that
bypasses the cache fails loudly instead of quietly reading production rows (the
loader itself swallows every exception, so without this guard a stray DB read
would degrade to an empty registry and a confusing ``RuntimeError`` far away).

Lives in ``tests/factories/`` rather than a conftest so it is imported by an
explicit full path at the call site::

    from tests.factories.graph_wiring import seed_model_configs

    seed_model_configs(monkeypatch, {"sonnet": "anthropic"})
"""

from __future__ import annotations

from typing import Mapping

from app.agents import model_config

__all__ = ["seed_model_configs", "api_name_for"]


def api_name_for(slug: str) -> str:
    """The synthetic ``api_name`` ``seed_model_configs`` assigns to a slug."""
    return f"{slug}-api"


def seed_model_configs(
    monkeypatch, providers: Mapping[str, str]
) -> dict[str, dict[str, str]]:
    """Pin ``model_config``'s slug -> provider registry to ``providers``.

    ``providers`` maps model slug -> provider string (``"google"``,
    ``"anthropic"``, ``"openrouter"``, ...). Each slug gets a deterministic
    ``api_name`` (see :func:`api_name_for`) so tests can assert on the exact
    model string that reaches LiteLLM.

    Pass ``{}`` to model "this slug resolves to nothing" — ``_get_config`` then
    raises, which is how the unresolvable-slug fallbacks are exercised.
    """
    configs = {
        slug: {"provider": provider, "api_name": api_name_for(slug)}
        for slug, provider in providers.items()
    }

    def _forbidden_db_load() -> None:  # pragma: no cover - only runs on a failure
        raise AssertionError(
            "model_config._load_configs_from_db was called in a test that pinned the "
            "registry — an agent factory bypassed the module cache and would have "
            "read the live ai_models table."
        )

    monkeypatch.setattr(model_config, "_model_configs", configs)
    monkeypatch.setattr(model_config, "_configs_loaded", True)
    monkeypatch.setattr(model_config, "_load_configs_from_db", _forbidden_db_load)
    return configs
