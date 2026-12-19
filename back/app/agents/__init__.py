"""Agent definitions for Postory.

``build_root_workflow`` is resolved LAZILY (PEP 562). Eagerly importing it here
meant that touching ANY module under ``app.agents`` — including leaf helpers with
no agent involvement at all, like ``app.agents.slug_compat`` or
``app.agents.tools.link_tools.youtube``, which four route modules import — built
the entire ADK graph and pulled in ``google.adk`` (~2.9 s) plus, transitively,
``litellm`` (~7.0 s).

Nothing imports the name from here: ``agent_runner`` already does a local
``from app.agents.graph import build_root_workflow`` at its call site, and every
other importer wants a submodule (``from app.agents import model_config``), which
never needed this line.
"""

from typing import TYPE_CHECKING


def __getattr__(name: str):
    if name == "build_root_workflow":
        from app.agents.graph import build_root_workflow

        globals()[name] = build_root_workflow
        return build_root_workflow
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted({*globals(), "build_root_workflow"})


if TYPE_CHECKING:
    from app.agents.graph import build_root_workflow

__all__ = ["build_root_workflow"]
