"""Validate MCP call schemas before FastMCP can log private invalid inputs."""
from __future__ import annotations

import inspect
import json
import re
from functools import lru_cache
from typing import Optional, get_args, get_type_hints

from fastmcp.exceptions import ValidationError as McpValidationError
from pydantic import BaseModel, ConfigDict, ValidationError, create_model

from app.mcp.errors import McpFailure
from app.schemas.storable_text import UNSTORABLE_TEXT, unstorable_path


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


def _field_names(annotation) -> set[str]:
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return set(annotation.model_fields).union(*(
            _field_names(field.annotation) for field in annotation.model_fields.values()
        ))
    return set().union(*(_field_names(arg) for arg in get_args(annotation)))


@lru_cache(maxsize=128)
def _call_model(fn):
    hints = get_type_hints(fn, include_extras=True)
    fields = {}
    names = set()
    for name, param in inspect.signature(fn).parameters.items():
        annotation = hints[name]
        fields[name] = (annotation, ... if param.default is inspect.Parameter.empty else param.default)
        names.add(name)
        names.update(_field_names(annotation))
    return create_model("McpArguments", __base__=InputModel, **fields), names


def operation_names(fn) -> set[str]:
    """Every schema-owned name an operation's arguments may carry: its
    parameters and the fields of the models they take."""
    try:
        return _call_model(fn)[1]
    except Exception:  # noqa: BLE001 — a REST-only body's hints may not resolve
        return set(inspect.signature(fn).parameters)


def safe_path(path, names: Optional[set[str]] = None) -> str:
    """``path`` as ``a.0.b``: list positions and schema names only.

    A piece outside ``names`` (or, with no ``names``, one not shaped like a
    schema name: a dict key such as an account id or the user's own word) is
    ``unknown_field`` — its spelling is client content.
    """
    def piece(part) -> str:
        if isinstance(part, int) and not isinstance(part, bool):
            return str(part)
        if isinstance(part, str) and (part in names if names is not None else _SCHEMA_NAME.match(part)):
            return part
        return "unknown_field"

    return ".".join(piece(part) for part in path)


#: A field name of ours (``first_comment``), never a key a user typed.
_SCHEMA_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")


def unstorable_failure(fn, kwargs: dict, args: tuple = ()) -> Optional[McpFailure]:
    """The refusal of an operation call whose text Postgres cannot store (a NUL,
    a lone UTF-16 surrogate: ``schemas/storable_text``), or ``None``.

    Checked at the door (``guard.run_guarded``), so no tool or route has to,
    and no driver error or 500 is reached later.
    """
    path = unstorable_path(kwargs)
    if path is None and args:
        path = unstorable_path(list(args))
    if path is None:
        return None
    field = safe_path(path, operation_names(fn))
    return McpFailure(
        f"`{field}` has a character Postory can't save (a NUL or an unpaired surrogate). "
        "Remove it and send again.",
        code="validation_failed",
        issues=[{"field": field, "code": UNSTORABLE_TEXT}],
    )


def validation_error_body(exc: ValidationError) -> dict:
    """A pydantic ``ValidationError`` raised inside an operation, as our error
    body: the house ``issues`` (schema names, positions, pydantic's type) and a
    sentence of ours — our own validator's (``Topic tag cannot contain '.' or
    '&'``) or one naming the field. Never pydantic's text, an input value, its
    context or documentation URL (``errors`` module invariant)."""
    issues, message = [], None
    for item in exc.errors(include_url=False, include_input=False)[:20]:
        loc = item["loc"]
        if item["type"] == UNSTORABLE_TEXT and not loc:
            # ``StorableTextModel`` refuses at the model: ``ctx.field`` says where.
            loc = [int(p) if p.isdigit() else p for p in str((item.get("ctx") or {}).get("field") or "").split(".") if p]
        field = safe_path(loc)
        issues.append({"field": field, "code": item["type"]})
        if message is not None:
            continue
        error = (item.get("ctx") or {}).get("error")
        if item["type"] == "value_error" and isinstance(error, ValueError) and str(error):
            message = str(error).rstrip(".") + "."
        elif item["type"] == UNSTORABLE_TEXT:
            message = (f"`{field}` has a character Postory can't save (a NUL or an unpaired "
                       "surrogate). Remove it and send again.")
    if message is None:
        message = f"`{issues[0]['field']}` is not valid." if issues and issues[0]["field"] else (
            "The arguments are not valid.")
    return {"code": "invalid_argument", "message": message, "issues": issues}


def validation_issues(exc: ValidationError, names: set[str], prefix: str = "") -> list[dict]:
    """Only schema-owned names and numeric positions survive an error path.

    Extra keys are client content too; never include their spelling or Pydantic's
    messages, input, context or documentation URL in responses or logs.
    """
    issues = []
    for item in exc.errors(include_url=False, include_context=False, include_input=False)[:20]:
        path = [str(piece) if isinstance(piece, int) else piece if piece in names else "unknown_field"
                for piece in item["loc"]]
        issues.append({"field": ".".join(([prefix] if prefix else []) + path), "code": item["type"]})
    return issues


#: A container param sent as a string that is not JSON of its shape
#: (``form_args`` decodes one that is): say what to send. Names only, never a value.
_JSON_SHAPES = {
    "list_type": "array", "tuple_type": "array", "set_type": "array",
    "dict_type": "object", "model_type": "object",
}


#: What a field takes, by Pydantic's error type: the sentence names our field
#: and our limit, never the value sent.
_TAKES = {
    "missing": "is required",
    "int_parsing": "must be a whole number", "int_type": "must be a whole number",
    "int_from_float": "must be a whole number",
    "float_parsing": "must be a number", "float_type": "must be a number",
    "bool_parsing": "must be true or false", "bool_type": "must be true or false",
    "string_type": "must be text",
    "list_type": "must be a list", "dict_type": "must be an object", "model_type": "must be an object",
    "literal_error": "must be {expected}", "enum": "must be {expected}",
    "too_short": "needs at least {min_length}", "string_too_short": "needs at least {min_length} characters",
    "too_long": "takes at most {max_length}", "string_too_long": "takes at most {max_length} characters",
    "greater_than_equal": "must be {ge} or more", "less_than_equal": "must be {le} or less",
    "greater_than": "must be more than {gt}", "less_than": "must be less than {lt}",
}


def _message(issues: list[dict], arguments, exc: ValidationError) -> str:
    sent = arguments if isinstance(arguments, dict) else {}
    for issue in issues:
        shape = _JSON_SHAPES.get(issue["code"])
        if shape and isinstance(sent.get(issue["field"]), str):
            return (f"`{issue['field']}` must be an {shape}, or a valid JSON {shape} as text: "
                    'a quote inside a text is written \\".')
    for issue, item in zip(issues, exc.errors(include_url=False, include_input=False)):
        takes = _TAKES.get(issue["code"])
        if takes and "unknown_field" not in issue["field"]:
            return f"`{issue['field']}` {takes.format(**(item.get('ctx') or {}))}."
    return "Tool arguments are not shaped as expected."


#: A hint for one schema issue, keyed by (tool, field, Pydantic error type) —
#: structured facts, never the message's words. A stale catalog
#: still sends ``bulk_drafts`` action ``delete`` (MCP 2.0.0).
_ISSUE_HINTS = {
    ("bulk_drafts", "action", "literal_error"): (
        "Use action archive. No tool deletes for good: only the user can delete a post that never went out, "
        "by hand in the Postory Archive."
    ),
}


def _models(annotation) -> list[type[BaseModel]]:
    """The models one value of ``annotation`` (through lists and unions) may be."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return [annotation]
    return [model for arg in get_args(annotation) for model in _models(arg)]


def _takes_hint(model: type[BaseModel], exc: ValidationError, names: set[str],
                tool: str = "") -> Optional[str]:
    """The fields an object takes, for the first unknown one sent in it
    (``posts.0 takes: …``; at the top level ``start_import takes: …``, its
    advertised parameters): our names, never the client's spelling (a client
    may send an account id under a name the tool lacks)."""
    from app.mcp.errors import unadvertised

    for item in exc.errors(include_url=False, include_context=False, include_input=False)[:20]:
        path = item["loc"][:-1]
        if item["type"] != "extra_forbidden":
            continue
        if not path:
            if not tool:
                continue
            hidden = unadvertised(tool)
            params = [p for p in model.model_fields if p not in hidden]
            return f"`{tool}` takes: {', '.join(params)}."
        at = [model]
        for piece in path:
            if not isinstance(piece, int):
                at = [found for m in at if piece in m.model_fields
                      for found in _models(m.model_fields[piece].annotation)]
        if len(at) == 1:
            fields = at[0].model_json_schema().get("properties") or {}
            return f"`{safe_path(path, names)}` takes: {', '.join(fields)}."
    return None


def validate_tool_arguments(name: str, arguments) -> None:
    # Lazy: the registry imports tools, which import this module's InputModel.
    from app.mcp.registry import TOOL_MANIFEST

    spec = TOOL_MANIFEST.get(name)
    if spec is None:
        return
    model, names = _call_model(spec.fn)
    failure = None
    try:
        model.model_validate(arguments or {})
    except ValidationError as exc:
        issues = validation_issues(exc, names)
        body = {"code": "invalid_argument", "message": _message(issues, arguments, exc), "issues": issues}
        hint = next((_ISSUE_HINTS[key] for issue in issues
                     if (key := (name, issue["field"], issue["code"])) in _ISSUE_HINTS), None)
        hint = hint or _takes_hint(model, exc, names, name)
        if hint:
            body["hint"] = hint
        failure = McpValidationError(json.dumps(body))
        failure.safe_issues = issues
        failure.safe_argument_names = sorted(set(arguments or {}) & set(model.model_fields))
    # Outside the except block: there is no private exception context for an
    # SDK handler, error reporter or traceback formatter to accidentally log.
    if failure is not None:
        raise failure
