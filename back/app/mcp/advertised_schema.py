"""The input schema a client is shown, shaped for form-building clients.

Pydantic publishes ``Optional[X] = None`` as ``anyOf: [<X>, {"type": "null"}]``
with ``"default": null``. Make.com's MCP Client builds its argument form from
the schema and renders any such ``anyOf`` as a plain TEXT field: an optional
list then reaches us as a JSON string (``update_draft`` got
``"parts": "[{\\"text\\": ...}]"``, refused as ``list_type``), and
an optional boolean loses its Yes/No control. A required list (plain
``type: array``) renders as a native list and works.

So the ADVERTISED schema collapses a nullable ``anyOf`` with one non-null
branch to that branch, keeping the property's own keywords (description,
title, a non-null default) and dropping ``"default": null``; a property with
more than one non-null branch is left alone. The collapsed branch loses its
``minItems``: Make refuses to SAVE a module whose optional list is empty
("posts: Array has less than 1 items", live 2026-12-12), and ``form_args``
takes such an empty list as not set. Validation is untouched and still
reads the Python signature — our pre-validator (``input_validation``) and
fastmcp's own ``TypeAdapter`` over the function — so an explicit ``null``,
which Make sends for every empty field, is still accepted
(``tests/unit/mcp/test_advertised_schema.py`` holds both). A JSON-string list
that still arrives is decoded before validation (``mcp/form_args``).

A retired parameter (``errors.RETIRED_PARAMS``) is not advertised either: a
form client showed ``reply_to`` as a field labelled "Retired". It stays in the
signature, so a client with a stale catalog that sends it gets our refusal.
A hidden alias (``errors.HIDDEN_PARAMS``) is left out the same way and still
accepted.
"""
from __future__ import annotations

from typing import Any

_NULL = {"type": "null"}


def _collapsed(node: dict) -> dict | None:
    branches = node.get("anyOf")
    if not isinstance(branches, list) or _NULL not in branches:
        return None
    others = [b for b in branches if b != _NULL]
    if len(others) != 1 or not isinstance(others[0], dict):
        return None
    own = {k: v for k, v in node.items() if k != "anyOf" and not (k == "default" and v is None)}
    return {**{k: v for k, v in others[0].items() if k != "minItems"}, **own}


def _collapse_all(schema: Any) -> Any:
    if isinstance(schema, list):
        return [_collapse_all(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    node = _collapsed(schema) or schema
    return {key: _collapse_all(value) for key, value in node.items()}


def advertised(schema: Any, hidden: frozenset[str] = frozenset()) -> Any:
    """``schema`` with every single-branch nullable ``anyOf`` collapsed, at any
    depth, and the top-level ``hidden`` parameters left out."""
    out = _collapse_all(schema)
    if not hidden or not isinstance(out, dict):
        return out
    if isinstance(out.get("properties"), dict):
        out["properties"] = {k: v for k, v in out["properties"].items() if k not in hidden}
    if isinstance(out.get("required"), list):
        out["required"] = [k for k in out["required"] if k not in hidden]
    return out
