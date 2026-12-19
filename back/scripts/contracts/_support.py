"""Shared plumbing for every contract extractor: paths and AST-literal helpers.

Covers the module-level path anchors of ``scripts/dump_contracts.py`` plus the
small ``_literal`` / ``_strings`` / ``_kwarg`` helpers that the AST index, the
literal resolver and the per-family extractors all reach for.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, Optional

BACK_DIR = Path(__file__).resolve().parents[2]
APP_DIR = BACK_DIR / "app"
OUT_DIR = BACK_DIR / "contracts"


def _literal(node: ast.expr) -> Any:
    """The literal value of ``node``, or ``None`` when it isn't one."""
    try:
        value = ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return None
    return value


def _strings(value: Any) -> set[str]:
    """Flatten a literal into the strings it contains."""
    if isinstance(value, str):
        return {value}
    if isinstance(value, (tuple, list, set, frozenset)):
        out: set[str] = set()
        for item in value:
            out |= _strings(item)
        return out
    return set()


def _kwarg(node: ast.Call, name: str) -> Optional[ast.expr]:
    for kw in node.keywords:
        if kw.arg == name:
            return kw.value
    return None
