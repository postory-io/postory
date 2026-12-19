"""Tool arguments as a form-building MCP client sends them (Make, Zapier).

Both build a form from our ``inputSchema`` and send what the form holds, which
differs from what a model sends in three ways (live tests 2026-10-23):

1. **A container param arrives as a JSON string.** Zapier renders an array of
   objects (``create_draft`` ``parts``) as one text field, Make any field in
   "Map" mode: ``"parts": "[{\\"text\\": ...}]"``. A top-level param typed list,
   tuple, dict or model whose value is a string that ``json.loads`` turns into
   that shape is replaced by the decoded value. Anything else is left as sent,
   so it still fails ``list_type`` (``input_validation`` then says the param
   takes a JSON array). What a person types there is taken as meant (Zapier,
   live 2026-12-12; was refused): a line break inside the JSON's text; plain
   text in a list of posts' parts is one part; plain ids or names, a list by
   commas or lines. Text that opens as JSON and is not valid stays refused.
2. **Fields of a previously chosen tool stay in the step.** Switching the tool
   keeps the old tool's fields (Make sends ``null`` for each empty one), which
   the user can no longer see. Of the top-level extras:
   * ``null`` or ``""`` is dropped (absent);
   * a name another tool declares (our own vocabulary, so naming it leaks
     nothing the client chose): a read-only tool drops it and answers
     ``ignored_fields``; any other tool refuses it by name (``not_a_parameter``)
     ``extra="forbid"`` exists so a misspelt or invented param on
     a write is never silently dropped;
   * any other name is left for validation: ``unknown_field`` /
     ``extra_forbidden``, never echoed.
3. **A field left empty arrives as ``""`` or ``[]``**, at any depth. One that the
   tool would refuse (a number, a list that takes at least one item, a choice)
   and that may be left out is taken as left out; a required one is still
   refused, and an empty value the tool accepts is passed as sent.

A model has habits of its own, each taken as meant (naming the right field in
the refusal did not stop them, a lost call each):

* ``account_id`` for our ``connection_id``, as ``list_accounts`` lists accounts,
  and ``draft_id`` for ``post_id``, as ``create_draft``
  answers a ``draft``: :data:`_SAME_AS`;
* ``create_draft`` with the post's text as a bare ``text``: one part, when neither ``parts`` nor ``posts`` is sent
  (:func:`_text_as_part`). ``update_draft`` still refuses it: ``parts`` there
  replaces every part, so a thread would lose the rest.
* the whole call wrapped as ``{"name": <this tool>, "arguments": {...}}``, a
  JSON-RPC ``tools/call`` body sent as the arguments (a custom client on an
  API key): the inner ``arguments`` (:func:`_unwrapped`).

Runs in ``McpTelemetryMiddleware.on_call_tool`` before both validators; the
cleaned arguments are what fastmcp's own validation and the tool receive.
Retired and hidden params (``errors.RETIRED_PARAMS``, ``HIDDEN_PARAMS``) are
declared, so they pass as sent.
"""
from __future__ import annotations

import copy
import inspect
import json
import logging
import re
import types
from contextvars import ContextVar, Token
from functools import lru_cache
from typing import Annotated, Any, Union, get_args, get_origin, get_type_hints

from fastmcp.exceptions import ValidationError as McpValidationError
from pydantic import BaseModel, ValidationError

logger = logging.getLogger(__name__)

_IGNORED: ContextVar[tuple[str, ...]] = ContextVar("mcp_ignored_fields", default=())
_MAX_ISSUES = 20
#: A name no tool declares -> the parameter it means, where the tool takes it.
_SAME_AS = {"account_id": "connection_id", "draft_id": "post_id"}


def _bare(annotation):
    """``annotation`` past ``Annotated`` and ``Optional``; None for a real union."""
    while True:
        origin = get_origin(annotation)
        if origin is Annotated:
            annotation = get_args(annotation)[0]
        elif origin in (Union, types.UnionType):
            others = [arg for arg in get_args(annotation) if arg is not type(None)]
            if len(others) != 1:
                return None
            annotation = others[0]
        else:
            return annotation


def _json_shape(annotation) -> type | None:
    """``list`` or ``dict``: the JSON value a top-level param takes, else None."""
    annotation = _bare(annotation)
    base = get_origin(annotation) or annotation
    if base in (list, tuple, set, frozenset):
        return list
    if base is dict or (isinstance(base, type) and issubclass(base, BaseModel)):
        return dict
    return None


def _typed_as(annotation) -> str | None:
    """How a person types a list param in one text field: ``words`` (a list of
    strings) or ``text`` (a list of objects that need no more than ``text``)."""
    args = get_args(_bare(annotation))
    item = _bare(args[0]) if args and _json_shape(annotation) is list else None
    if item is str:
        return "words"
    if isinstance(item, type) and issubclass(item, BaseModel) and "text" in item.model_fields and all(
        name == "text" or not field.is_required() for name, field in item.model_fields.items()
    ):
        return "text"
    return None


@lru_cache(maxsize=128)
def _shapes(fn) -> dict[str, type | None]:
    hints = get_type_hints(fn, include_extras=True)
    return {name: _json_shape(hints[name]) for name in inspect.signature(fn).parameters}


@lru_cache(maxsize=128)
def _typed(fn) -> dict[str, str | None]:
    hints = get_type_hints(fn, include_extras=True)
    return {name: _typed_as(hints[name]) for name in inspect.signature(fn).parameters}


def _opens_as_json(value: str) -> bool:
    """Whether ``value`` was meant as JSON: an object, or a list of objects,
    lists or strings (``[New] our post`` is a post's text)."""
    return re.match(r'\s*(\{|\[\s*([{\["]|\]\s*$))', value) is not None


def _as_typed(kind: str | None, value: str) -> list | None:
    if kind is None or not value.strip() or _opens_as_json(value):
        return None
    if kind == "text":
        return [{"text": value}]
    # A comma may stand inside a link: there it parts two only before the next one.
    links = value.strip().lower().startswith("https://")
    return [word for piece in re.split(r"\n|,(?=\s*https://)" if links else r"[,\n]", value) if (word := piece.strip())]


def decode_containers(fn, arguments: dict) -> dict:
    """``arguments`` with each container param of ``fn`` sent as a string
    decoded: its JSON, else what a person typed (:func:`_typed_as`)."""
    shapes, typed = _shapes(fn), _typed(fn)
    out = dict(arguments)
    for name, value in arguments.items():
        shape = shapes.get(name)
        if shape is None or not isinstance(value, str):
            continue
        try:
            # strict=False: a mapped text brings its own line breaks.
            decoded = json.loads(value, strict=False)
        except ValueError:
            decoded = None
        if not isinstance(decoded, shape):
            decoded = _as_typed(typed[name], value)
        if decoded is not None:
            out[name] = decoded
    return out


def _refusals(model, arguments: dict) -> list[dict]:
    try:
        model.model_validate(arguments)
    except ValidationError as exc:
        return exc.errors(include_url=False, include_context=False, include_input=False)
    return []


def _holder(arguments: dict, path: tuple) -> dict | None:
    """The object of ``arguments`` whose key is ``path``'s last piece, else None."""
    at: Any = arguments
    for piece in path[:-1]:
        if isinstance(at, dict) and piece in at or isinstance(at, list) and isinstance(piece, int) and piece < len(at):
            at = at[piece]
        else:
            return None
    return at if isinstance(at, dict) and path and path[-1] in at else None


def drop_refused_empties(fn, arguments: dict) -> dict:
    """``arguments`` without each ``""`` or ``[]`` that ``fn`` refuses and does
    not require (an empty field of a form is a field not filled in)."""
    from app.mcp.input_validation import _call_model

    model = _call_model(fn)[0]
    empty = {}
    for item in _refusals(model, arguments):
        path = tuple(item["loc"])
        holder = _holder(arguments, path)
        if item["type"] != "extra_forbidden" and holder is not None and holder[path[-1]] in ("", []):
            empty[path] = holder[path[-1]]
    if not empty:
        return arguments
    out = copy.deepcopy(arguments)
    for path in empty:
        del _holder(out, path)[path[-1]]
    for item in _refusals(model, out):
        path = tuple(item["loc"])
        if item["type"] == "missing" and path in empty:
            _put_back(out, path, empty[path])
    return out


def _put_back(arguments: dict, path: tuple, value: Any) -> None:
    at: Any = arguments
    for piece in path[:-1]:
        at = at[piece]
    at[path[-1]] = value


def _as_declared(own, arguments: dict) -> dict:
    """``arguments`` with each :data:`_SAME_AS` name sent as the parameter it
    means. Two different values stay as sent, so validation refuses the call
    instead of one account or draft being picked over the other."""
    out = dict(arguments)
    for name, meant in _SAME_AS.items():
        if name in own or meant not in own or name not in out:
            continue
        if out.get(meant) in (None, "", out[name]):
            out[meant] = out.pop(name)
    return out


def _text_as_part(tool: str, arguments: dict) -> dict:
    """``create_draft``'s bare ``text`` as the one part it means; with ``parts`` or ``posts`` beside it, as sent."""
    text = arguments.get("text")
    if tool != "create_draft" or not isinstance(text, str) or not text.strip():
        return arguments
    if arguments.get("parts") or arguments.get("posts"):
        return arguments
    return {**{k: v for k, v in arguments.items() if k not in ("text", "parts", "posts")}, "parts": [{"text": text}]}


def _unwrapped(tool: str, own: dict, arguments: dict) -> dict:
    """The inner arguments of a call sent whole as ``{"name": tool, "arguments": {...}}``."""
    if set(arguments) != {"name", "arguments"} or "name" in own or "arguments" in own:
        return arguments
    inner = arguments["arguments"]
    return inner if arguments["name"] == tool and isinstance(inner, dict) else arguments


def normalize(tool: str, arguments: Any) -> tuple[Any, tuple[str, ...]]:
    """(the arguments the tool is validated and called with, the names ignored)."""
    from app.mcp.registry import MUTATING_CLASSES, TOOL_MANIFEST  # the registry imports the tools

    spec = TOOL_MANIFEST.get(tool)
    if spec is None or not isinstance(arguments, dict):
        return arguments, ()
    own = _shapes(spec.fn)
    kept, ignored, foreign = {}, [], []
    arguments = _unwrapped(tool, own, arguments)
    for name, value in _text_as_part(tool, _as_declared(own, arguments)).items():
        if name in own:
            kept[name] = value
        elif value is None or value == "":
            continue
        elif any(name in _shapes(other.fn) for other in TOOL_MANIFEST.values()):
            (ignored if spec.tool_class not in MUTATING_CLASSES else foreign).append(name)
        else:
            kept[name] = value
    if foreign:
        raise _not_a_parameter(
            tool, foreign[:_MAX_ISSUES], sorted(set(kept) & set(own)), takes_parts="parts" in own,
        )
    if ignored:
        logger.info("MCP %s ignored fields of another tool: %s", tool, ", ".join(ignored))
    return drop_refused_empties(spec.fn, decode_containers(spec.fn, kept)), tuple(ignored)


def _not_a_parameter(
    tool: str, names: list[str], sent: list[str], *, takes_parts: bool = False,
) -> McpValidationError:
    issues = [{"field": name, "code": "not_a_parameter"} for name in names]
    listed = ", ".join(f"`{name}`" for name in names)
    verb = "belongs" if len(names) == 1 else "belong"
    # A model's own guess, not a form leftover: say where the post's text goes.
    where = ' The post\'s text goes in `parts`: [{"text": "…"}].' if takes_parts and "text" in names else ""
    failure = McpValidationError(json.dumps({
        "code": "invalid_argument",
        "message": (
            f"{listed} {verb} to another tool, not `{tool}`.{where} A form client (Make, Zapier) keeps "
            "fields from a previously chosen tool: remove it, or add a new step for this tool."
        ),
        "issues": issues,
    }))
    failure.safe_issues = issues
    failure.safe_argument_names = sorted(set(sent) | set(names))
    return failure


def begin(ignored: tuple[str, ...]) -> Token:
    return _IGNORED.set(ignored)


def end(token: Token) -> None:
    _IGNORED.reset(token)


def with_ignored(result: Any) -> Any:
    """A dict result gains ``ignored_fields`` when this call dropped any."""
    names = _IGNORED.get()
    if names and isinstance(result, dict):
        return {**result, "ignored_fields": list(names)}
    return result
