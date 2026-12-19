"""Which tool arguments are Postory's own vocabulary, and may be recorded as-is.

``registry.default_args_summary`` records every string as its LENGTH, because a
string argument can be a query or a draft body. That also hid the arguments
whose value is the whole point of the record: ``list_scheduled(status=
"active")`` and ``status="failed"`` are both 6 characters. A parameter
annotated ``Literal[...]`` of strings (or ``Optional[Literal[...]]``, or either
inside ``Annotated``) can only ever hold one of OUR strings — fastmcp validates
it against the schema before the tool runs — so its value is recorded verbatim,
and only when it is one of the declared choices.

Read once per tool, at decorator time. The choices reach ``default_args_summary``
through a ContextVar the wrapper sets around the summarizer, so a tool's own
``summarize_args`` that builds on ``default_args_summary`` gets them too.
"""

from __future__ import annotations

import logging
import types
import typing
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Callable, Iterator, Mapping, Optional

logger = logging.getLogger(__name__)

Choices = Mapping[str, frozenset[str]]

_CURRENT: ContextVar[Optional[Choices]] = ContextVar("mcp_arg_choices", default=None)


def _string_literals(annotation: Any) -> Optional[frozenset[str]]:
    origin = typing.get_origin(annotation)
    if origin is typing.Annotated:
        return _string_literals(typing.get_args(annotation)[0])
    if origin is typing.Literal:
        values = typing.get_args(annotation)
        if values and all(isinstance(v, str) for v in values):
            return frozenset(values)
        return None
    if origin in (typing.Union, types.UnionType):
        members = [a for a in typing.get_args(annotation) if a is not type(None)]
        found = [_string_literals(a) for a in members]
        if found and all(f is not None for f in found):
            return frozenset().union(*found)
    return None


def literal_choices(fn: Callable[..., Any]) -> dict[str, frozenset[str]]:
    """``{param: allowed strings}`` for every string-Literal parameter of ``fn``."""
    try:
        hints = typing.get_type_hints(fn, include_extras=True)
    except Exception:  # noqa: BLE001 — an unresolvable hint just means lengths
        logger.debug("MCP literal arguments unreadable for %s", fn, exc_info=True)
        return {}
    out: dict[str, frozenset[str]] = {}
    for name, annotation in hints.items():
        if name == "return":
            continue
        choices = _string_literals(annotation)
        if choices:
            out[name] = choices
    return out


def current() -> Choices:
    return _CURRENT.get() or {}


@contextmanager
def choices_in_effect(choices: Choices) -> Iterator[None]:
    token = _CURRENT.set(choices)
    try:
        yield
    finally:
        _CURRENT.reset(token)
