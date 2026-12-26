"""No MCP tool name reaches a ``/api/v1`` answer (B5b qa).

An operation's sentences are written for an AI app ("call preflight_publish",
"offer set_default_account", "say yes in this chat"); REST answers the route
sentence for the source's ``hint_id`` / ``message_id`` (``api/v1_rest_text``).
This scan reads ``app/`` for every sentence a refusal or an answer carries —
an ``McpFailure`` message or ``hint``, a dict's or a body's ``note`` / ``hint``
/ ``message`` / ``write_choice`` — and fails when one names a registered MCP
tool (``registry.TOOL_MANIFEST``) or the chat without an id in the same call,
dict or function, or when an id has no REST sentence. So a new tool-naming
sentence on a REST path cannot ship in MCP words.

Modules only MCP-only tools run (REST never calls them) are left out, each
with its reason.
"""

from __future__ import annotations

import ast
import re

import pytest

from app.edition import source_files, source_path
from app.api.v1_rest_text import REST_TEXT

pytestmark = pytest.mark.unit


#: Paths REST never runs: tool surfaces' docstrings and the MCP-only tools.
SKIP_PREFIXES = (
    "mcp/prompts", "mcp/server", "mcp/widgets", "mcp/parked", "agents/",
    # MCP-only by the exception list (`test_mcp_rest_parity.py`): chat
    # files and the upload card; REST uploads through POST /api/v1/media.
    "mcp/media_chat_ops.py",    # attach_media_from_chat
    "mcp/upload_card",          # the chat upload card
    "mcp/tools_media_chat.py",
    "services/lifecycle_emails/",  # letters: "the chat" there is the reader's AI app
    # The MCP protocol's own argument pass (observe.py, form clients); REST
    # bodies are checked by their pydantic models.
    "mcp/form_args.py",
    # Claude's connector only (an AI app's OAuth grant): a REST
    # caller holds an API key, which is never refused there.
    "mcp/claude_catalog.py",
)
FAILURES = {"McpFailure", "Denied", "RateLimited", "Unavailable", "invalid_argument"}
TEXT_KEYS = ("note", "hint", "message", "write_choice", "fetch_hint")
ID_KEYS = ("hint_id", "message_id")
#: Words that put the reader in an AI chat ("say yes in this chat", "files
#: pasted in an AI chat"): wrong on REST as a tool name is.
CHAT_WORDS = r"this chat|an AI chat|the chat\b"
#: What an f-string field holding a tool name reads as (``_slot``).
TOOL_SLOT = "<tool>"


def _tool_words() -> re.Pattern:
    import app.main  # noqa: F401 — fills TOOL_MANIFEST
    from app.mcp.registry import TOOL_MANIFEST

    names = sorted(TOOL_MANIFEST, key=len, reverse=True)
    return re.compile(
        r"(?<![A-Za-z0-9_])(" + "|".join(map(re.escape, names)) + r")(?![A-Za-z0-9_])|" + CHAT_WORDS + "|" + TOOL_SLOT
    )


@pytest.fixture(scope="module")
def trees() -> dict[str, ast.Module]:
    """``app/`` parsed once for the scans of this file."""
    return {str(source_path(p).relative_to("app")): ast.parse(p.read_text(encoding="utf-8")) for p in source_files()}


def _text(node, consts: dict) -> str | None:
    """What a string expression can say: literals, f-string constant parts,
    module constants (any module: they are imported by name), ``+``, ``.format``
    and both arms of ``a if c else b``."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(
            v.value if isinstance(v, ast.Constant)
            # A field naming a local sentence (`{where}`) says what it holds.
            else consts.get(v.value.id) or _slot(v) if isinstance(v.value, ast.Name)
            else _slot(v)
            for v in node.values
        )
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        parts = [_text(node.left, consts), _text(node.right, consts)]
        return "".join(p for p in parts if p) or None
    if isinstance(node, ast.Name):
        return consts.get(node.id)
    if isinstance(node, ast.IfExp):
        if _rest_test(node.test):  # REST reads only its own arm
            return _text(node.body, consts)
        parts = [_text(node.body, consts), _text(node.orelse, consts)]
        return " | ".join(p for p in parts if p) or None
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("format", "replace"):
        return _text(node.func.value, consts)
    return None


def _rest_test(test) -> bool:
    """``rest`` or ``<caller>.transport == "rest"``: the branch REST takes."""
    if isinstance(test, ast.Name):
        return test.id == "rest"
    return (
        isinstance(test, ast.Compare) and getattr(test.left, "attr", None) == "transport"
        and len(test.comparators) == 1 and getattr(test.comparators[0], "value", None) == "rest"
        and isinstance(test.ops[0], ast.Eq)
    )


def _locals(scope, consts: dict) -> dict:
    """The function's own string names (``short = f"…"``) over the module
    constants, so a sentence built in a local and then stored is read too."""
    found = dict(consts)
    for node in ast.walk(scope):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            if (value := _text(node.value, found)):
                found[node.targets[0].id] = value
    return found


def _slot(value: ast.FormattedValue) -> str:
    """An f-string field: a tool name passed in (``{preflight_tool}``,
    ``{PREFLIGHT_TOOL}``) is a tool name all the same."""
    expr = value.value
    name = getattr(expr, "id", None) or getattr(expr, "attr", None) or ""
    return TOOL_SLOT if "tool" in name.lower() else "{}"


def _constants(trees) -> dict:
    consts: dict = {}
    for _ in range(3):  # constants built from other constants, across modules
        for tree in trees.values():
            for node in tree.body:
                if isinstance(node, ast.Assign) and (value := _text(node.value, consts)):
                    for target in node.targets:
                        if isinstance(target, ast.Name):
                            consts[target.id] = value
    return consts


def _ids_in(scope) -> set:
    """Which id keys a scope sets: ``hint_id=`` keywords, ``"hint_id":`` keys,
    ``x["hint_id"] =``. ``hint_id`` covers ``hint``, ``note`` and
    ``write_choice``; ``message_id`` covers ``message``."""
    found = set()
    for node in ast.walk(scope):
        if isinstance(node, ast.keyword) and node.arg in ID_KEYS:
            found.add(node.arg)
        elif isinstance(node, ast.Dict):
            found |= {k.value for k in node.keys if isinstance(k, ast.Constant) and k.value in ID_KEYS}
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                key = getattr(getattr(target, "slice", None), "value", None)
                if isinstance(target, ast.Subscript) and key in ID_KEYS:
                    found.add(key)
    return found


def _unmarked(trees) -> list[str]:
    words = _tool_words()
    consts = _constants(trees)
    out = []
    for rel, tree in trees.items():
        if rel.startswith(SKIP_PREFIXES):
            continue
        scopes = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for scope in scopes:
            ids = _ids_in(scope)
            local = _locals(scope, consts)
            for node in ast.walk(scope):
                hits: list[tuple[str, str | None]] = []
                marked: set = set()
                if isinstance(node, ast.Call) and (getattr(node.func, "id", None) or getattr(node.func, "attr", None)) in FAILURES:
                    kw = {k.arg: k.value for k in node.keywords if k.arg}
                    if node.args:
                        hits.append(("message", _text(node.args[0], local)))
                    if "hint" in kw:
                        hits.append(("hint", _text(kw["hint"], local)))
                    marked = set(kw) & set(ID_KEYS)
                elif isinstance(node, ast.Dict):
                    for key, value in zip(node.keys, node.values):
                        if isinstance(key, ast.Constant) and key.value in TEXT_KEYS:
                            hits.append((key.value, _text(value, local)))
                    marked = ids
                elif isinstance(node, (ast.Assign, ast.AugAssign)):
                    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                    for target in targets:
                        key = getattr(getattr(target, "slice", None), "value", None)
                        if isinstance(target, ast.Subscript) and key in TEXT_KEYS:
                            hits.append((key, _text(node.value, local)))
                    marked = ids
                if "note" in scope.name and (
                    isinstance(node, ast.Return) and node.value is not None
                    or isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "append" and node.args
                ):
                    # A function building a note returns it, or appends its
                    # sentences to a list it joins (the performance
                    # note named start_import on REST).
                    hits.append(("note", _text(node.value if isinstance(node, ast.Return) else node.args[0], local)))
                    marked = ids
                for field, text in hits:
                    needed = "message_id" if field == "message" else "hint_id"
                    if text and (m := words.search(text)) and needed not in marked:
                        out.append(f"{rel}:{node.lineno} {field} names {m.group(0)!r}")
    return sorted(set(out))


def test_no_sentence_on_a_rest_path_names_an_mcp_tool_without_an_id(trees):
    assert _unmarked(trees) == []


def test_no_rest_sentence_names_an_mcp_tool():
    words = _tool_words()
    for key, fields in REST_TEXT.items():
        for text in fields.values():
            assert not words.search(text), (key, text)


def test_every_next_tool_has_a_rest_route(trees):
    """An answer's ``"next": "<tool>"`` is a route on REST (``REST_NEXT``):
    ``POST /api/v1/imports`` once answered ``next: get_import_run``."""
    from app.api.v1_rest_text import REST_NEXT, rest_text

    import app.main  # noqa: F401 — fills TOOL_MANIFEST
    from app.mcp.registry import TOOL_MANIFEST

    nexts = set()
    for rel, tree in trees.items():
        if rel.startswith(SKIP_PREFIXES):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values):
                    if isinstance(key, ast.Constant) and key.value == "next":
                        nexts.update(v for v in _id_values(value) if v in TOOL_MANIFEST)
    assert {"list_accounts"} <= nexts
    assert nexts <= set(REST_NEXT), nexts - set(REST_NEXT)
    words = _tool_words()
    assert not any(words.search(route) for route in REST_NEXT.values())
    body = rest_text({"run_id": "r1", "status": "running", "next": "get_import_run"})
    assert body["next"] == "GET /api/v1/imports/r1"


def test_the_slot_horizon_note_names_the_route_on_rest():
    """A slot list cut at the 30-day horizon: MCP names schedule_draft, REST
    the schedule route — appended to a note already there on both."""
    from datetime import datetime, timedelta, timezone

    from app.mcp.slots_ops import _within_horizon

    now = datetime(2026, 11, 16, tzinfo=timezone.utc)
    slots = [(now + timedelta(days=d), None) for d in (1, 2, 40)]
    for rest, want, gone in ((False, "schedule_draft", "/api/v1"), (True, "POST /api/v1/drafts/{post_id}/schedule", "schedule_draft")):
        body = {"note": "First."}
        kept = _within_horizon(list(slots), now, 3, body, rest=rest)
        assert len(kept) == 2
        assert body["note"].startswith("First. Only 2 slot(s) fit before ")
        assert want in body["note"] and gone not in body["note"]


def _id_values(node) -> list:
    """The fixed ids an expression can be: a literal, or either arm of ``a if c else b``."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.IfExp):
        return _id_values(node.body) + _id_values(node.orelse)
    return []


def test_every_id_set_in_app_has_a_rest_sentence(trees):
    found = set()
    for tree in trees.values():
        for node in ast.walk(tree):
            if isinstance(node, ast.keyword) and node.arg in ID_KEYS:
                found.update(_id_values(node.value))
            elif isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values):
                    if isinstance(key, ast.Constant) and key.value in ID_KEYS:
                        found.update(_id_values(value))
            elif isinstance(node, ast.Assign) and any(
                getattr(getattr(t, "slice", None), "value", None) in ID_KEYS for t in node.targets
            ):
                found.update(_id_values(node.value))
    assert {"refresh_running", "refresh_price", "account_choice.has_default"} <= found
    assert found <= set(REST_TEXT), found - set(REST_TEXT)


def test_the_partial_reconnect_note_names_the_platform_and_the_counts():
    """MCP's note says "The Threads account" and "1 of 3 parts"; REST words the
    same facts, filled from the answer's own fields — never the field names."""
    from app.api.v1_rest_text import rest_text

    body = rest_text({
        "note": "mcp words", "hint_id": "publish_failed_reconnect_partial",
        "platform": "threads", "published_part_count": 1, "part_count": 3, "post_id": "p1",
    })
    assert "The Threads account must be reconnected" in body["note"]
    assert "1 of 3 parts went out" in body["note"]
    assert "POST /api/v1/drafts/p1/preflight" in body["note"]
    assert "{" not in body["note"]


def test_the_performance_note_names_the_import_route_on_rest():
    from datetime import datetime, timedelta, timezone

    from app.mcp.performance_ops import _note

    low = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat()
    body = {"metrics_as_of": {"early_snapshots": 1, "early_oldest_posted_at": low}}

    rest = _note(body, "posts", True, rest=True)
    mcp = _note(body, "posts", True)

    assert "a refresh (POST /api/v1/imports, 1 credit" in rest
    assert "start_import" not in rest
    assert "a refresh (start_import, 1 credit" in mcp
    assert "a refresh re-reads posts' counts only" in _note(body, "replies", True, rest=True)
    assert "API key" in _note(body, "posts", False, rest=True)


def test_a_running_refresh_keeps_its_age_sentence_in_rest_words():
    """REST swaps a hint by its id and kept losing "last refreshed N
    ago". The age comes back from the block's own fields; MCP's hint is
    untouched (the read's running refresh)."""
    import copy

    from app.api.v1_rest_text import REST_TEXT, rest_text
    from app.mcp.archive_freshness import REFRESHING_ACTION, age_lead

    stale = {
        "stale": True, "hint_id": "refresh_running",
        "posts": {"last_refresh_at": "2026-11-20T08:00:00+00:00", "age_hours": 26, "age_minutes": 1560},
        "hint": f"Posts were last refreshed 26 h ago. {REFRESHING_ACTION}",
    }
    before = copy.deepcopy(stale)
    hint = rest_text({"freshness": stale})["freshness"]["hint"]
    assert hint == f"Posts were last refreshed 26 h ago. {REST_TEXT['refresh_running']['hint']}"
    assert "get_import_run" not in hint and "GET /api/v1/imports/" in hint
    assert stale == before and stale["hint"].startswith(age_lead(stale))



def test_the_note_on_showing_a_picture_in_a_chat_stays_with_ai_apps():
    from app.api.v1_rest_text import rest_text
    from app.mcp.tools_post_media import add_media_note

    body = add_media_note({"items": [{"id": "p1", "media_view": {"tool": "get_post_media"}}]})
    assert "media_note" in body
    assert "media_note" not in rest_text(body)


def test_no_id_is_worded_twice():
    """The last of two entries under one id wins in silence (12-12: a new voice's quote named the writing profile's
    route, both were ``voice_quote``), so no id is in both modules, or twice in one."""
    import ast
    import inspect
    from collections import Counter

    from app.api import v1_rest_text, v1_rest_text_ops

    keys = [key.value for module in (v1_rest_text, v1_rest_text_ops)
            for node in ast.walk(ast.parse(inspect.getsource(module))) if isinstance(node, ast.Dict)
            for key, value in zip(node.keys, node.values)
            if isinstance(key, ast.Constant) and isinstance(value, ast.Dict)]
    assert [k for k, n in Counter(keys).items() if n > 1] == []
