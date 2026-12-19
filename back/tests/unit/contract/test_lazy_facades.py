"""The PEP 562 lazy package facades must keep resolving to the real objects.

Four ``__init__.py`` files re-export names through ``__getattr__`` instead of
importing them, to keep ``litellm`` and the ADK graph off the ``app.main`` import
path (that is worth ~10 s per pytest-xdist worker). The mechanism has one sharp
edge, which shipped as a bug once and is what this module exists to prevent:

    A lazily re-exported NAME must never equal a SUBMODULE name.

``__getattr__`` is consulted only when the attribute is missing. Importing
``pkg.thing`` anywhere makes the import system ``setattr(pkg, "thing", <module>)``,
after which the lazy function is unreachable — so ``from pkg import thing`` yields
a module or a function depending purely on which import ran first.
"""

import importlib
import pkgutil

import pytest

FACADES = [
    "app.agents",
    "app.agents.graph",
    "app.agents.tools",
    "app.services",
]


def _lazy_names(package) -> dict[str, str]:
    """The facade's name -> defining-module map. ``app.agents`` hardcodes one name."""
    if hasattr(package, "_LAZY"):
        return dict(package._LAZY)
    return {"build_root_workflow": "app.agents.graph"}


@pytest.mark.parametrize("dotted", FACADES)
def test_lazy_names_never_collide_with_a_submodule(dotted):
    package = importlib.import_module(dotted)
    submodules = {m.name for m in pkgutil.iter_modules(package.__path__)}
    collisions = sorted(set(_lazy_names(package)) & submodules)
    assert not collisions, (
        f"{dotted} lazily re-exports {collisions}, which is also a submodule name. "
        "Whichever binding lands on the package last wins, so the name resolves to "
        "a module or a function depending on import order. Import it from the leaf "
        "module at the call site instead."
    )


@pytest.mark.parametrize("dotted", FACADES)
def test_lazy_names_resolve_to_the_real_object(dotted):
    package = importlib.import_module(dotted)
    for name, module_name in _lazy_names(package).items():
        assert getattr(package, name) is getattr(
            importlib.import_module(module_name), name
        ), f"{dotted}.{name} does not resolve to {module_name}.{name}"


@pytest.mark.parametrize("dotted", FACADES)
def test_dunder_all_matches_what_the_facade_can_resolve(dotted):
    package = importlib.import_module(dotted)
    assert sorted(package.__all__) == sorted(_lazy_names(package))
