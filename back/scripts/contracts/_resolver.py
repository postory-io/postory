"""The "Literal resolution, including one hop of parameter propagation" section
of ``scripts/dump_contracts.py``.

Turns an arbitrary expression into the set of strings it can hold, following
module-level constants and — one hop only — function parameters.
"""

from __future__ import annotations

import ast
from typing import Optional

from ._index import AppIndex
from ._support import _kwarg, _literal, _strings


def _enclosing_functions(tree: ast.Module) -> dict[ast.AST, ast.AST]:
    """child -> nearest enclosing FunctionDef/AsyncFunctionDef (or the module)."""
    owner: dict[ast.AST, ast.AST] = {}

    def walk(node: ast.AST, current: ast.AST) -> None:
        for child in ast.iter_child_nodes(node):
            owner[child] = current
            nxt = child if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else current
            walk(child, nxt)

    walk(tree, tree)
    return owner


def _param_index(func: ast.AST, name: str) -> Optional[tuple[int, str]]:
    if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return None
    args = func.args
    positional = list(args.posonlyargs) + list(args.args)
    for i, arg in enumerate(positional):
        if arg.arg == name:
            return i, name
    for arg in args.kwonlyargs:
        if arg.arg == name:
            return -1, name
    return None


class LiteralResolver:
    """Resolve an expression to the set of strings it can hold.

    Handles: string constants, tuples/lists of them, module-level constants
    (followed through ``from x import y``), and — one hop only — a function
    parameter, by looking at what every call site in ``app/`` passes for it.
    That last hop is what turns ``upsert(type=email_type)`` into the six billing
    notification types, without hand-listing them.
    """

    def __init__(self, index: AppIndex) -> None:
        self.index = index
        self._owners: dict[str, dict[ast.AST, ast.AST]] = {}

    def owners(self, modname: str) -> dict[ast.AST, ast.AST]:
        if modname not in self._owners:
            self._owners[modname] = _enclosing_functions(self.index.trees[modname])
        return self._owners[modname]

    def resolve(self, modname: str, node: ast.expr, *, follow_params: bool = True) -> set[str]:
        literal = _literal(node)
        if literal is not None:
            return _strings(literal)
        if isinstance(node, ast.Name):
            value = self.index.resolve_name(modname, node.id)
            if value is not None:
                return _strings(value)
            if follow_params:
                return self._from_parameter(modname, node)
        if isinstance(node, ast.Attribute):
            value = self.index.resolve_name(modname, node.attr)
            if value is not None:
                return _strings(value)
        return set()

    def _from_parameter(self, modname: str, node: ast.Name) -> set[str]:
        owner = self.owners(modname).get(node)
        while owner is not None and not isinstance(
            owner, (ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            owner = self.owners(modname).get(owner)
        if owner is None:
            return set()
        slot = _param_index(owner, node.id)
        if slot is None:
            return set()
        pos, name = slot
        out: set[str] = set()
        for call_mod, call in self.index.calls():
            if self.index.callee(call_mod, call) != owner.name:
                continue
            kw = _kwarg(call, name)
            if kw is not None:
                out |= self.resolve(call_mod, kw, follow_params=False)
            elif 0 <= pos < len(call.args):
                out |= self.resolve(call_mod, call.args[pos], follow_params=False)
        return out
