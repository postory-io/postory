"""The "AST index over back/app" section of ``scripts/dump_contracts.py``.

Parses every ``app.*`` module once and keeps the three symbol tables the
extractors need to follow a literal back to where it was written.
"""

from __future__ import annotations

import ast
from functools import cached_property
from typing import Any, Iterator, Optional

from app.edition import source_files, source_path

from ._support import _literal


class AppIndex:
    """Parsed ``app.*`` modules plus enough symbol tables to resolve literals.

    Only three things are tracked, because only three are needed: module-level
    string/tuple constants, ``from x import y`` aliases (so a constant can be
    followed to the module that defines it), and the module each ``ast.Call``
    lives in.
    """

    def __init__(self) -> None:
        self.trees: dict[str, ast.Module] = {}
        self.consts: dict[str, dict[str, Any]] = {}
        self.aliases: dict[str, dict[str, tuple[str, str]]] = {}

        for path in source_files():
            rel = source_path(path).with_suffix("")
            modname = ".".join(rel.parts)
            if modname.endswith(".__init__"):
                modname = modname[: -len(".__init__")]
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            except SyntaxError:  # pragma: no cover - a broken app file fails elsewhere
                continue
            self.trees[modname] = tree
            self.consts[modname] = _module_constants(tree)
            self.aliases[modname] = _module_aliases(tree, modname)

    def callee(self, modname: str, node: ast.Call) -> str:
        """Original name of the callee, seeing through ``import ... as``.

        ``analytics_capture(...)`` in a module that did
        ``from app.services.analytics import capture as analytics_capture``
        answers ``capture`` — without this, 20 of the 24 product analytics call sites are
        invisible to the walk.
        """
        func = node.func
        if isinstance(func, ast.Name):
            target = self.aliases.get(modname, {}).get(func.id)
            return target[1] if target else func.id
        if isinstance(func, ast.Attribute):
            return func.attr
        return ""

    @cached_property
    def _calls(self) -> list[tuple[str, ast.Call]]:
        return [(modname, node) for modname, tree in self.trees.items()
                for node in ast.walk(tree) if isinstance(node, ast.Call)]

    def calls(self) -> Iterator[tuple[str, ast.Call]]:
        """Every call in the app; the trees are walked once, whoever asks."""
        return iter(self._calls)

    def resolve_name(self, modname: str, name: str, _seen: frozenset = frozenset()) -> Any:
        """Value of a module-level constant, following ``from x import y``."""
        if (modname, name) in _seen:
            return None
        consts = self.consts.get(modname, {})
        if name in consts:
            return consts[name]
        target = self.aliases.get(modname, {}).get(name)
        if target is None:
            return None
        src_mod, src_name = target
        return self.resolve_name(src_mod, src_name, _seen | {(modname, name)})


def _module_constants(tree: ast.Module) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for node in tree.body:
        targets: list[ast.expr] = []
        value: Optional[ast.expr] = None
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        if value is None:
            continue
        literal = _literal(value)
        if literal is None:
            continue
        for target in targets:
            if isinstance(target, ast.Name):
                out[target.id] = literal
    return out


def _module_aliases(tree: ast.Module, modname: str) -> dict[str, tuple[str, str]]:
    """``local name -> (source module, original name)`` for ``from x import y``."""
    package = modname.rsplit(".", 1)[0] if "." in modname else modname
    out: dict[str, tuple[str, str]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        if node.level:  # relative import
            base = package
            for _ in range(node.level - 1):
                base = base.rsplit(".", 1)[0] if "." in base else base
            source = f"{base}.{node.module}" if node.module else base
        else:
            source = node.module or ""
        if not source.startswith("app"):
            continue
        for alias in node.names:
            out[alias.asname or alias.name] = (source, alias.name)
    return out
