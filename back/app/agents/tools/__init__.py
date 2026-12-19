"""ADK tools attached to the graph LLM agent (consultant).

``hand_off_to_writer`` is consultant-only: it is how the Post assistant starts the
writer pipeline without writing posts itself.

The post/draft management "tools" that used to live here are not agent tools
anymore — the graph pipelines call their ``*_core`` implementations directly
(``post_core.py`` / ``post_core_manage.py``).

The tool functions are resolved LAZILY (PEP 562). Eagerly importing them
made this package a bridge from the route layer into the agent stack: a route
that imports a leaf helper such as
``app.agents.tools.link_tools.html_parse`` imports this
package, which pulled ``web_search`` -> the whole ADK graph.

A NAME IN THE MAP BELOW MUST NEVER MATCH A SUBMODULE NAME. Importing
``app.agents.tools.<x>`` anywhere makes the import system ``setattr`` the
*module* onto this package, which permanently shadows a lazily-resolved
function of the same name — ``__getattr__`` is only consulted when the
attribute is missing, so it never fires again. The old eager
``from app.agents.tools.web_search import web_search`` won that race by
construction (it imported the submodule, then rebound the name over it); a lazy
entry loses it whenever something else imports the submodule first. That is why
``web_search`` is NOT in the map: ``graph/pipeline/dispatch.py`` imports
``app.agents.tools.web_search`` for ``record_web_sources``, and the one consumer
of the coroutine (``graph/consultant.py``) imports
it from the leaf module directly. The other names have no submodule of the same name.

Submodule imports (``from app.agents.tools import web_search``) are
untouched — those names are not in the map, ``__getattr__`` raises
``AttributeError``, and the import system imports the submodule as before.
"""

from typing import TYPE_CHECKING

# name -> module that defines it (see the docstring: never a submodule's name)
_LAZY: dict[str, str] = {
    "get_my_posts": "app.agents.tools.historical_posts_tools",
    "hand_off_to_writer": "app.agents.tools.handoff",
}


def __getattr__(name: str):
    module_name = _LAZY.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module

    value = getattr(import_module(module_name), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *_LAZY})


if TYPE_CHECKING:
    from app.agents.tools.handoff import hand_off_to_writer
    from app.agents.tools.historical_posts_tools import get_my_posts

__all__ = [
    "get_my_posts",
    "hand_off_to_writer",
]
