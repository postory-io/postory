"""``v1_invoke.STATUS_BY_CODE`` — every refusal code has a reviewed HTTP status.

The scan reads ``app/`` for every ``McpFailure`` (or subclass) and every
``LimitExceeded`` raised with a literal or module-constant ``code``, and every
subclass's own ``code``: a new
refusal code without a status in the table fails here, so a REST client never
gets a guessed status for it.
"""

from __future__ import annotations

import ast
from datetime import datetime, timedelta, timezone
from functools import cache
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.api.v1_invoke import STATUS_BY_CODE, problem_response, status_for
from app.edition import source_files, source_path
from app.mcp import errors

pytestmark = pytest.mark.unit

BASE = "McpFailure"


def _trees() -> dict[Path, ast.Module]:
    return {p: ast.parse(p.read_text(encoding="utf-8")) for p in source_files()}


def _failure_classes(trees) -> set[str]:
    """``McpFailure`` and every class in ``app/`` that derives from it."""
    bases: dict[str, set[str]] = {}
    for tree in trees.values():
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                bases.setdefault(node.name, set()).update(
                    b.id if isinstance(b, ast.Name) else getattr(b, "attr", "") for b in node.bases
                )
    family = {BASE}
    while True:
        grown = family | {name for name, parents in bases.items() if parents & family}
        if grown == family:
            return family
        family = grown


def _string_constants(trees) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for tree in trees.values():
        for node in tree.body:
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) \
                    and isinstance(node.value.value, str):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        out.setdefault(target.id, set()).add(node.value.value)
    return out


def _code_values(node, consts) -> set[str]:
    """The strings a ``code=`` expression can be: a literal, a module constant,
    either side of ``a or b`` / ``a if c else b``. A runtime value
    (``exc.code``, ``issue["code"]``) is passed through, not a new code."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.Name):
        return set(consts.get(node.id, ()))
    if isinstance(node, ast.BoolOp):
        return set().union(*(_code_values(v, consts) for v in node.values))
    if isinstance(node, ast.IfExp):
        return _code_values(node.body, consts) | _code_values(node.orelse, consts)
    return set()


@cache
def raised_codes() -> dict[str, str]:
    """code -> one place it is raised."""
    trees = _trees()
    # A plan cap (`plan_limits.LimitExceeded`) reaches REST through
    # `problem_response` too: its codes need a reviewed status as well.
    family = _failure_classes(trees) | {"LimitExceeded"}
    consts = _string_constants(trees)
    found: dict[str, str] = {}
    for path, tree in trees.items():
        where = str(source_path(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name in family:
                for stmt in node.body:
                    if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Constant) \
                            and any(isinstance(t, ast.Name) and t.id == "code" for t in stmt.targets):
                        found.setdefault(stmt.value.value, where)
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
            if name not in family:
                continue
            for kw in node.keywords:
                if kw.arg != "code":
                    continue
                for value in _code_values(kw.value, consts):
                    found.setdefault(value, where)
    return found


def test_the_scan_sees_the_known_refusals():
    codes = raised_codes()
    # A scan that found nothing would pass the next test vacuously.
    assert {"scope_required", "account_choice_required", "credit_limit", "too_large"} <= set(codes)


#: Codes REST never answers, each with why — kept off STATUS_BY_CODE so the
#: public API reference (``build_agent_bundle``) does not list them.
MCP_ONLY_CODES = {
    # Claude's connector only (an AI app's OAuth grant); a REST
    # caller holds an API key, which is never refused so.
    "not_offered_in_claude",
    # A chat host's file that arrived as a reference (`generate_post` `files`):
    # `/api/v1/generations` takes no `files`.
    "file_not_received",
    # A generation's schedule: raised by ``generation_schedule.principal``, caught in ``studio_actions``; the
    # answer carries it as a warning.
    "schedule_not_allowed",
}


def test_every_raised_failure_code_has_a_status():
    missing = {code: where for code, where in raised_codes().items()
               if code not in STATUS_BY_CODE and code not in MCP_ONLY_CODES}
    assert not missing, (
        "These McpFailure codes have no HTTP status in app/api/v1_invoke.py "
        f"STATUS_BY_CODE — add each with the status a REST client should get: {missing}"
    )


def test_the_class_decides_an_unlisted_code():
    assert status_for(errors.Denied("x", code="new_denial"), "new_denial") == 403
    assert status_for(errors.RateLimited("x", code="new_cap"), "new_cap") == 429
    assert status_for(errors.Unavailable("x", code="new_down"), "new_down") == 503
    assert status_for(errors.McpFailure("x", code="new_plain"), "new_plain") == 400
    assert status_for(HTTPException(status_code=418), "request_failed") == 418
    assert status_for(RuntimeError("bug"), "internal_error") == 500


def test_a_rate_limit_answers_retry_after_and_problem_json():
    reset = datetime.now(timezone.utc) + timedelta(seconds=30)
    response = problem_response(errors.RateLimited("Slow down.", reset_at=reset.isoformat()))
    assert response.status_code == 429
    assert response.media_type == "application/problem+json"
    assert 29 <= int(response.headers["Retry-After"]) <= 31
