"""ADK 2 graph-based agent engine (Workflow paradigm) — the only engine.

The classic Agent/Runner orchestrator was removed after the graph migration;
old sessions keep working (same state keys, legacy "root_agent" events are
treated as conversation history).

The two public names resolve lazily (PEP 562) instead of being imported here.
Importing ``workflow`` eagerly made this package impossible to enter from a
leaf: ``app.agents.tools.web_search`` imports
``app.agents.graph.pipeline.usage_state``, which initialises this package, which
pulled in ``workflow -> posts_workflow -> pipeline.dispatch``, which imports
``web_search`` right back — a cycle that only stayed hidden while
``app/agents/__init__.py`` pre-loaded the whole graph for every importer. Lazy,
both entry directions work.
"""

from typing import TYPE_CHECKING

# name -> module that defines it
_LAZY: dict[str, str] = {
    "build_root_workflow": "app.agents.graph.workflow",
    "is_internal_graph_author": "app.agents.shared.event_authors",
}


def __getattr__(name: str):
    """Import the defining submodule on first attribute access, then cache it."""
    module_name = _LAZY.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module

    value = getattr(import_module(module_name), name)
    globals()[name] = value  # subsequent lookups skip __getattr__ entirely
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *_LAZY})


if TYPE_CHECKING:  # keep type checkers and IDEs seeing the real symbols
    from app.agents.graph.workflow import build_root_workflow
    from app.agents.shared.event_authors import is_internal_graph_author

__all__ = ["build_root_workflow", "is_internal_graph_author"]
