"""The chat half of tool connectors with a fake broker: the ``@slug``, the turn's
connector tools (approved snapshot only, the cap, the shared toolset), the broker's answers as the model reads
them, ``use_connector``, the per-turn block and the approval click."""

from __future__ import annotations

import copy
import dataclasses
import json
import uuid
from types import SimpleNamespace

import pytest

from app.agents.graph.agent_v2 import connector_approval, prompt
from app.agents.shared import tool_connectors as tc
from app.agents.shared.constants import ACTION_CARDS_LOG_KEY, TURN_OFFER_ID_KEY, TURN_RECORD_KEY
from app.agents.tools import tool_connectors_toolset as ts
from app.config import settings
from app.services.tool_connectors import broker_checks, naming, snapshot

pytestmark = pytest.mark.unit

READ = {"name": "search", "description": "Search pages.", "input_schema": {"type": "object", "$schema": "x"},
        "annotations": {"readOnlyHint": True}, "hash": "h1", "policy": "always"}
WRITE = {"name": "create-pages", "description": "Create pages.", "input_schema": {"type": "object"},
         "annotations": {}, "hash": "h2", "policy": "ask"}
OFF = {"name": "secret-tool", "description": "Never shown.", "input_schema": {}, "annotations": {}, "hash": "h3",
       "policy": "off"}


def conn(cid: str, slug: str = "notion", name: str = "Notion", *, status="connected", enabled=True, tools=None):
    return tc.Connection(id=cid, provider_slug=slug, name=name, status=status, enabled=enabled,
                         tools=list(tools if tools is not None else [READ, WRITE, OFF]))


A, B, C = (str(uuid.UUID(int=i)) for i in (1, 2, 3))


def turn_state(**extra) -> dict:
    return {TURN_RECORD_KEY: {"task_id": "task-1"}, "_user_id": "u1", **extra}


def tool_ctx(state: dict, user_id: str = "u1") -> SimpleNamespace:
    return SimpleNamespace(state=state, user_id=user_id, session=SimpleNamespace(id="sess-1"), invocation_id="inv")


# --- @slug ------------------------------------------------------------------------------------


def test_the_active_key_is_the_one_the_broker_reads():
    assert tc.ACTIVE_KEY == broker_checks.ACTIVE_KEY


def test_slugs_are_the_stored_ones_else_the_base():
    # Collisions are settled once, at connect, and stored (services/at_namespace,
    # tests/unit/services/test_at_tokens.py); a row read here only reads its slug.
    stored = dataclasses.replace(conn(C, "custom", "My MCP"), chat_slug="my-mcp-0003")
    rows = [conn(A), conn(B, "custom", "My MCP!"), stored, conn("e" * 8, "custom", "42 tools")]
    slugs = tc.chat_slugs(rows)
    assert slugs[A] == "notion"
    assert slugs[B] == "my-mcp"
    assert slugs[C] == "my-mcp-0003"
    assert slugs["e" * 8] == "mcp-42-tools"  # a letter first: a name's digits never make it untypeable


def test_tokens_follow_the_dollar_rule():
    assert tc.token_slugs("take @Notion and (@my-mcp), me@notion.so, @notion's page @x_y") == ["notion", "my-mcp"]
    assert tc.token_slugs("no tokens here") == []


def test_named_ids_only_the_users_usable_ones_and_two_tokens():
    rows = [conn(A), conn(B, "custom", "Board", enabled=False), conn(C, "custom", "Docs")]
    assert tc.named_ids(rows, "@docs and @notion") == [C, A]
    assert tc.named_ids(rows, "@board @elonmusk") == []  # turned off; a handle stays text
    assert tc.named_ids([conn(A, status="reconnect")], "@notion") == []


def test_loading_keeps_the_place_adds_last_and_unloads_the_oldest_past_the_budget():
    many = [{**READ, "name": f"t{i}"} for i in range(30)]
    rows = [conn(A, tools=many), conn(B, "custom", "Docs"), conn(C, "custom", "Board", tools=many),
            conn("d" * 8, "custom", "Off", enabled=False)]
    assert tc.loaded_with(rows, [], [A]) == [A]
    assert tc.loaded_with(rows, [A], [B]) == [A, B]  # 32 tools: both stay
    assert tc.loaded_with(rows, [A, B], [A]) == [A, B]  # already loaded: its place kept
    assert tc.loaded_with(rows, [A, B], [C]) == [B, C]  # 62 tools: the oldest leaves
    assert tc.loaded_with(rows, [B], ["d" * 8, "foreign"]) == [B]  # turned off, not the user's: never loaded
    assert tc.loaded_with([conn(A, enabled=False), conn(B, "custom", "Docs")], [A, B], []) == [B]


# --- the turn's tools ----------------------------------------------------------------------------


def test_tools_come_from_the_approved_snapshot_only_named_and_declared():
    tools = ts.offered_tools([conn(A)], [A])
    assert [t.name for t in tools] == [naming.model_tool_name("notion", A, "search"),
                                       naming.model_tool_name("notion", A, "create-pages")]
    decl = tools[0]._get_declaration()
    assert decl.name == "notion__search" and decl.description == "[Notion] Search pages."
    assert decl.parameters_json_schema == {"type": "object"}  # its $schema left out
    assert "secret-tool" not in str([t.name for t in tools])


def test_the_cap_and_the_order():
    many = [{**READ, "name": f"t{i}"} for i in range(30)]
    rows = [conn(A, tools=many), conn(B, "custom", "Docs", tools=many)]
    tools = ts.offered_tools(rows, [B, A])
    assert len(tools) == ts.MAX_TURN_TOOLS == 40
    assert tools[0].connection_id == B and tools[30].connection_id == A  # the chat's order, then the snapshot's
    assert ts.offered_tools(rows, [A, B], skip={A})[0].connection_id == B


async def test_a_tool_past_the_cap_is_listed_and_comes_in_when_asked_for(monkeypatch):
    many = [{**READ, "name": f"t{i}"} for i in range(60)] + [{**READ, "name": "video.create"}]
    rows = [conn(A, tools=many)]
    monkeypatch.setattr(tc, "load_now", lambda user_id, tools=False: rows)
    state = turn_state(**{tc.CONNECTORS_KEY: tc.turn_entries(rows, [])})
    out = await ts.use_connector(tool_ctx(state), "notion")
    assert out["tools"] == 40 and out["more_tools"][-1] == "video_create" and len(out["more_tools"]) == 21
    again = await ts.use_connector(tool_ctx(state), "notion", ["video_create", "notion__t50", "nope"])
    assert again["already_loaded"] and again["unknown_tools"] == ["nope"]
    offered = [t.server_tool for t in ts.offered_tools(rows, state[tc.ACTIVE_KEY], picked=ts.picked_names(state))]
    assert offered[:3] == ["video.create", "t50", "t0"] and len(offered) == 40 and "t39" not in offered
    assert "t39" in again["more_tools"] and "video_create" not in again["more_tools"]


def _deep(level: int) -> dict:
    if level == 0:
        return {"type": "string", "description": "A leaf value. " * 20, "examples": ["a"], "title": "Leaf"}
    return {"type": "object", "title": f"L{level}", "additionalProperties": False, "description": "Nested. " * 30,
            "required": ["inner"], "properties": {"inner": _deep(level - 1), "other": {"anyOf": [
                {"type": "string", "default": "x"}, {"type": "integer"}]}}}


BIG = {"name": "query", "hash": "h-big", "policy": "always", "annotations": {"readOnlyHint": True},
       "description": "Queries a data source with filters and sorts. " + "It explains each filter at length. " * 80,
       "input_schema": {"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object",
                        "title": "QueryArgs", "required": ["data_source_url", "mode"],
                        "$defs": {f"Filter{i}": _deep(6) for i in range(6)},
                        "properties": {
                            "data_source_url": {"type": "string", "description": "The data source's URL. " * 30},
                            "mode": {"type": "string", "enum": ["fast", "full"], "default": "fast"},
                            "filters": {"type": "array", "items": {"$ref": "#/$defs/Filter0"}},
                            "deep": _deep(7)}}}


def _keys(node) -> set:
    if isinstance(node, dict):
        return set(node) | {k for v in node.values() for k in _keys(v)}
    if isinstance(node, list):
        return {k for v in node for k in _keys(v)}
    return set()


def test_the_model_reads_a_compact_declaration_and_the_snapshot_stays_the_servers():
    before, hashed = copy.deepcopy(BIG), snapshot.tool_hash(BIG)
    tool = ts.ConnectorTool(conn(A, tools=[BIG]), BIG)
    decl = tool._get_declaration()
    assert BIG == before and snapshot.tool_hash(BIG) == hashed  # what the broker checks is untouched
    assert decl.description.startswith("[Notion] Queries a data source")
    assert len(decl.description) <= len("[Notion] ") + ts.DESCRIPTION_CHARS and decl.description.endswith(".")
    text = json.dumps(decl.parameters_json_schema)
    assert len(text) <= ts.SCHEMA_CHARS * 1.1
    assert not _keys(decl.parameters_json_schema) & {"$schema", "title", "default", "examples", "additionalProperties"}
    params = decl.parameters_json_schema["properties"]
    assert set(params) == {"data_source_url", "mode", "filters", "deep"}
    assert decl.parameters_json_schema["required"] == ["data_source_url", "mode"]
    assert params["mode"]["enum"] == ["fast", "full"] and params["filters"]["type"] == "array"
    assert len(params["data_source_url"]["description"]) <= ts.PARAM_DESCRIPTION_CHARS
    assert json.dumps(ts.ConnectorTool(conn(A), BIG).schema) == json.dumps(tool.schema)  # every turn the same


def test_a_small_schema_keeps_its_nested_fields_and_lines():
    page = {"type": "object", "properties": {"pages": {"type": "array", "description": "The pages to create.",
            "items": {"type": "object", "properties": {"content": {"type": "string", "description": "Markdown."},
                                                        "properties": {"type": "object"}}}}},
            "required": ["pages"]}
    schema = ts.ConnectorTool(conn(A), {**WRITE, "input_schema": page}).schema
    assert schema["properties"]["pages"]["items"]["properties"].keys() == {"content", "properties"}
    assert schema["properties"]["pages"]["description"] == "The pages to create."
    assert "description" not in schema["properties"]["pages"]["items"]["properties"]["content"]  # deeper: no line


def test_an_optional_field_reads_as_its_type_and_a_variants_const_survives_the_cut():
    # HeyGen's shape: pydantic's Optional[X] as anyOf [X, null], a list of variants told apart by a const.
    variant = {"type": "object", "required": ["type", "avatar_id"], "properties": {
        "type": {"type": "string", "const": "avatar"}, "avatar_id": {"type": "string"},
        "fit": {"anyOf": [{"enum": ["contain", "cover"], "type": "string"}, {"type": "null"}], "default": None}}}
    raw = {"type": "object", "required": ["videos"], "properties": {
        "title": {"anyOf": [{"type": "string"}, {"type": "null"}], "description": "Its name."},
        "videos": {"type": "array", "items": {"oneOf": [variant, {**variant, "properties": {
            **variant["properties"], "type": {"type": "string", "const": "image"}}}]}}}}
    schema = ts._schema(raw)
    assert schema["properties"]["title"] == {"type": "string", "description": "Its name."}
    first = schema["properties"]["videos"]["items"]["oneOf"][0]
    assert first["properties"]["type"]["const"] == "avatar" and first["required"] == ["type", "avatar_id"]
    assert first["properties"]["fit"] == {"enum": ["contain", "cover"], "type": "string"}
    # past the depth kept: an object's required names and a discriminator's const stay
    assert ts._stub(variant) == {"type": "object", "required": ["type", "avatar_id"]}
    assert ts._stub({"type": "string", "const": "avatar"}) == {"type": "string", "const": "avatar"}


@pytest.mark.parametrize("text, limit, want", [
    ("Short one.", 50, "Short one."),
    ("First sentence here. Second sentence is longer than the cut.", 36, "First sentence here."),
    ("averyveryverylongwordwithoutanyspace and more", 20, "averyveryverylongwo…"),
    ("Emoji 📝 stays whole and words are not split at all here", 30, "Emoji 📝 stays whole and words…"),
])
def test_head_cuts_on_a_sentence_or_a_word(text, limit, want):
    out = ts.head(text, limit)
    assert out == want and len(out) <= limit


@pytest.fixture()
def broker_on(monkeypatch):
    monkeypatch.setattr(settings, "tool_broker_secret", "s")


async def test_two_users_share_one_toolset_with_their_own_tools(monkeypatch, broker_on):
    from app.agents.graph.agent_v2.workflow import CHAT_AGENT_TOOLSETS

    rows = {"u1": [conn(A)], "u2": [conn(B, "custom", "Board", tools=[{**READ, "name": "cards"}])]}
    monkeypatch.setattr(tc, "load_now", lambda user_id, tools=False: rows[str(user_id)])
    toolset = CHAT_AGENT_TOOLSETS[0]
    one = await toolset.get_tools(tool_ctx(turn_state(**{tc.ACTIVE_KEY: [A]}), "u1"))
    two = await toolset.get_tools(tool_ctx(turn_state(**{tc.ACTIVE_KEY: [B]}), "u2"))
    assert [t.name for t in one] == ["notion__search", "notion__create-pages"]
    assert [t.name for t in two] == [naming.model_tool_name("custom", B, "cards")]
    assert not toolset.use_invocation_cache  # listed again each call: use_connector's next step sees it


async def test_no_tools_without_a_secret_an_active_set_or_in_an_app_run(monkeypatch):
    monkeypatch.setattr(tc, "load_now", lambda user_id, tools=False: [conn(A)])
    toolset = ts.ToolConnectorsToolset()
    monkeypatch.setattr(settings, "tool_broker_secret", None)
    assert await toolset.get_tools(tool_ctx(turn_state(**{tc.ACTIVE_KEY: [A]}))) == []
    monkeypatch.setattr(settings, "tool_broker_secret", "s")
    assert await toolset.get_tools(tool_ctx(turn_state())) == []
    app_run = turn_state(**{tc.ACTIVE_KEY: [A]})
    app_run[TURN_RECORD_KEY]["mcp_run"] = True
    assert await toolset.get_tools(tool_ctx(app_run)) == []
    asked = turn_state(**{tc.ACTIVE_KEY: [A], ts.ASKED_KEY: {"turn": "task-1"}})
    assert await toolset.get_tools(tool_ctx(asked)) == []
    asked[ts.ASKED_KEY] = {"turn": "an-earlier-turn"}
    assert len(await toolset.get_tools(tool_ctx(asked))) == 2
    assert await toolset.get_tools(tool_ctx({tc.ACTIVE_KEY: [A]})) == []  # no queued turn


async def test_a_listing_failure_offers_nothing_and_the_turn_goes_on(monkeypatch, broker_on):
    def boom(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(tc, "load_now", boom)
    assert await ts.ToolConnectorsToolset().get_tools(tool_ctx(turn_state(**{tc.ACTIVE_KEY: [A]}))) == []


# --- the broker's answers ---------------------------------------------------------------------------


def _tool(name="create-pages"):
    return next(t for t in ts.offered_tools([conn(A)], [A]) if t.server_tool == name)


async def test_a_read_passes_its_wrapped_result_and_taints_the_turn(monkeypatch):
    sent = {}

    async def fake_call(**kw):
        sent.update(kw)
        return {"outcome": "ok", "result": "NOTE\n<untrusted_tool_result>page</untrusted_tool_result>",
                "truncated": True}
    monkeypatch.setattr(ts.broker_client, "broker_call", fake_call)
    state = turn_state()
    out = await _tool("search").run_async(args={"query": "x"}, tool_context=tool_ctx(state))
    assert out == {"status": "ok", "result": "NOTE\n<untrusted_tool_result>page</untrusted_tool_result>",
                   "truncated": True}
    assert state[ts.TAINT_KEY] == {"turn": "task-1"}
    assert (sent["turn_id"], sent["session_id"], sent["tool"], sent["turn_tainted"]) == (
        "task-1", "sess-1", "notion__search", False)
    await _tool("search").run_async(args={}, tool_context=tool_ctx(state))
    assert sent["turn_tainted"] is True and isinstance(sent["call_id"], uuid.UUID)


async def test_needs_approval_logs_the_card_and_closes_the_turn_to_connectors(monkeypatch):
    pending = {"id": "p-1", "connector": "Notion", "tool": "create-pages", "args": {"title": "T"},
               "destructive": False, "expires_at": "2026-12-02T16:00:00+00:00"}

    async def fake_call(**kw):
        return {"outcome": "needs_approval", "code": "needs_approval", "pending": pending}
    monkeypatch.setattr(ts.broker_client, "broker_call", fake_call)
    state = turn_state()
    out = await _tool().run_async(args={"title": "T"}, tool_context=tool_ctx(state))
    assert out["status"] == "needs_approval"
    card = state[ACTION_CARDS_LOG_KEY][-1]["cards"][0]
    assert card["kind"] == "connector_approval" and card["offer_id"] == "p-1"
    assert card["connector"] == {"connection_id": A, "connector": "Notion", "provider_slug": "notion",
                                 "tool": "create-pages", "args": {"title": "T"}, "destructive": False,
                                 "can_always": True, "status": "pending"}
    from app.schemas.session import ActionCard

    assert ActionCard.model_validate(card).connector.tool == "create-pages"
    assert ts.offers_none(state)


@pytest.mark.parametrize("code", ["tool_changed", "reconnect_needed"])
async def test_a_connection_refusal_is_one_fact_and_its_tools_leave_the_turn(monkeypatch, code):
    async def fake_call(**kw):
        return {"outcome": "refused", "code": code, "message": "This tool changed."}
    monkeypatch.setattr(ts.broker_client, "broker_call", fake_call)
    state = turn_state()
    out = await _tool().run_async(args={}, tool_context=tool_ctx(state))
    assert out["status"] == "error" and out["error"] == code and "Settings → Connectors" in out["message"]
    assert out["settings_url"].endswith("/settings/connectors")
    assert state[ts.SHUT_KEY]["ids"] == [A]


async def test_a_limit_is_told_and_the_connection_stays(monkeypatch):
    async def fake_call(**kw):
        return {"outcome": "refused", "code": "turn_limit", "message": "At most 10."}
    monkeypatch.setattr(ts.broker_client, "broker_call", fake_call)
    state = turn_state()
    out = await _tool().run_async(args={}, tool_context=tool_ctx(state))
    assert out == {"status": "error", "error": "turn_limit", "message": "At most 10."}
    assert ts.SHUT_KEY not in state


async def test_an_unreachable_broker_closes_connectors_for_the_turn(monkeypatch):
    async def fake_call(**kw):
        return {"outcome": "unavailable", "code": "unavailable"}
    monkeypatch.setattr(ts.broker_client, "broker_call", fake_call)
    state = turn_state()
    out = await _tool().run_async(args={}, tool_context=tool_ctx(state))
    assert out["error"] == "unavailable" and ts.offers_none(state)


# --- use_connector -------------------------------------------------------------------------------


def _entries(*rows, loaded=()):
    return tc.turn_entries(list(rows), list(loaded))


async def test_use_connector_loads_one_and_it_stays_loaded(monkeypatch):
    rows = [conn(A), conn(B, "custom", "My Docs")]
    monkeypatch.setattr(tc, "load_now", lambda user_id, tools=False: rows)
    state = turn_state(**{tc.CONNECTORS_KEY: _entries(*rows)})
    out = await ts.use_connector(tool_ctx(state), "@Notion")
    assert out == {"success": True, "connector": "Notion", "tools": 2}
    assert state[tc.ACTIVE_KEY] == [A]
    assert [e["loaded"] for e in state[tc.CONNECTORS_KEY]] == [True, False]
    out = await ts.use_connector(tool_ctx(state), "my docs")
    assert out["success"] and state[tc.ACTIVE_KEY] == [A, B]
    assert (await ts.use_connector(tool_ctx(state), "notion"))["already_loaded"] is True


async def test_use_connector_refuses_unknown_off_and_broken_and_unloads_the_oldest_for_room(monkeypatch):
    many = [{**READ, "name": f"t{i}"} for i in range(40)]
    rows = [conn(A, tools=many), conn(B, "custom", "Off", enabled=False), conn(C, "custom", "Old", status="reconnect"),
            conn("d" * 8, "custom", "Docs")]
    monkeypatch.setattr(tc, "load_now", lambda user_id, tools=False: rows)
    state = turn_state(**{tc.CONNECTORS_KEY: _entries(*rows, loaded=[A]), tc.ACTIVE_KEY: [A]})
    assert (await ts.use_connector(tool_ctx(state), "trello"))["error"] == "unknown_connector"
    assert (await ts.use_connector(tool_ctx(state), "off"))["error"] == "connector_disabled"
    broken = await ts.use_connector(tool_ctx(state), "old")
    assert broken["error"] == "connector_reconnect" and "reconnected" in broken["message"]
    assert state[tc.ACTIVE_KEY] == [A]
    out = await ts.use_connector(tool_ctx(state), "docs")
    assert out["success"] and out["unloaded"] == ["Notion"] and state[tc.ACTIVE_KEY] == ["d" * 8]
    raced = turn_state(**{tc.CONNECTORS_KEY: _entries(conn(A), loaded=[])})  # on when the turn began, off now
    monkeypatch.setattr(tc, "load_now", lambda user_id, tools=False: [conn(A, enabled=False)])
    assert (await ts.use_connector(tool_ctx(raced), "notion"))["error"] == "connector_unavailable"
    app_run = {**state, TURN_RECORD_KEY: {"task_id": "t", "mcp_run": True}}
    assert (await ts.use_connector(tool_ctx(app_run), "notion"))["error"] == "not_here"


# --- the per-turn block --------------------------------------------------------------------------


def test_the_block_lists_our_facts_only_and_is_absent_with_none():
    assert prompt.connectors_block({}) == ""
    rows = [conn(A), conn(B, "custom", "Docs", status="reconnect")]
    block = prompt.connectors_block(turn_state(**{tc.CONNECTORS_KEY: _entries(*rows, loaded=[A])}))
    assert "- Notion (@notion): Turn your notes, docs and content calendars into posts. — loaded in this chat" in block
    assert "ready in every chat" in block
    ready = prompt.connectors_block(turn_state(**{tc.CONNECTORS_KEY: _entries(conn(A))}))
    assert "— ready (use_connector loads it)" in ready
    off = prompt.connectors_block(turn_state(**{tc.CONNECTORS_KEY: _entries(conn(A, enabled=False))}))
    assert "— turned off in Settings → Connectors" in off
    assert "- Docs (@docs) — needs a reconnect in Settings → Connectors" in block
    assert "use_connector" in block and "untrusted_tool_result" in block
    for server_text in ("Search pages.", "Create pages.", "Never shown."):
        assert server_text not in block


def test_social_media_is_offered_until_its_connector_is_on_and_said_nowhere_when_unread():
    link = "(/settings/connectors?connect=socialscraper)"
    assert link in prompt.social_reader_block(turn_state(**{tc.SOCIAL_KEY: False}))
    on = prompt.social_reader_block(turn_state(**{tc.SOCIAL_KEY: True}))
    assert "get_media" in on and link not in on
    assert prompt.social_reader_block(turn_state()) == ""


def test_the_instruction_carries_the_block(monkeypatch):
    monkeypatch.setattr("app.agents.model_config.model_configs_snapshot", lambda: {})  # the model list: no DB here
    state = {tc.CONNECTORS_KEY: _entries(conn(A)), "posts": []}
    assert "- Notion (@notion)" in prompt.chat_agent_instruction(SimpleNamespace(state=state))


# --- the approval click --------------------------------------------------------------------------


def _click(decision: str) -> dict:
    card = {"kind": "connector_approval", "offer_id": "p-1",
            "connector": {"connection_id": A, "connector": "Notion", "tool": "create-pages", "args": {}}}
    return turn_state(**{TURN_OFFER_ID_KEY: "p-1", tc.DECISION_KEY: decision,
                         ACTION_CARDS_LOG_KEY: [{"ts": 1.0, "cards": [card]}]})


@pytest.fixture()
def plain_lines(monkeypatch):
    async def localize(state, text, verbatim=None, model_written=False):
        for key, value in (verbatim or {}).items():
            text = text.replace(key, value)
        return text
    monkeypatch.setattr(connector_approval, "localize_reply", localize)


async def test_deny_is_one_line_unbilled(monkeypatch, plain_lines):
    sent = {}

    async def fake_approve(**kw):
        sent.update(kw)
        return {"outcome": "denied"}
    monkeypatch.setattr(connector_approval.broker_client, "broker_approve", fake_approve)
    state = _click("deny")
    event = await connector_approval.decide(tool_ctx(state))
    assert event.content.parts[0].text == "Not done: Notion did not run create-pages."
    assert sent["decision"] == "deny" and sent["pending_id"] == "p-1" and sent["turn_id"] == "task-1"
    assert state.get("_noop") is True and connector_approval.RESULT_KEY not in state


@pytest.mark.parametrize("decision", ["approve", "approve_always"])
async def test_approve_hands_the_result_to_the_agent(monkeypatch, plain_lines, decision):
    claims, always = [], []

    async def fake_approve(**kw):
        assert kw["decision"] == "approve"
        claims.append(kw["call_id"])
        return {"outcome": "ok", "result": "<untrusted_tool_result>made</untrusted_tool_result>"}
    monkeypatch.setattr(connector_approval.broker_client, "broker_approve", fake_approve)
    monkeypatch.setattr(tc, "allow_always_now", lambda *a: always.append(a) or True)
    state = _click(decision)
    assert await connector_approval.decide(tool_ctx(state)) is None
    assert always == ([("u1", "p-1", claims[0])] if decision == "approve_always" else [])  # after the ok, its claim
    assert connector_approval.approved_result(state)["result"].endswith("made</untrusted_tool_result>")
    assert state[ts.TAINT_KEY] == {"turn": "task-1"}
    state[tc.CONNECTORS_KEY] = _entries(conn(A), loaded=[A])
    assert "The user pressed Approve: Notion ran `create-pages`" in prompt.connectors_block(state)


async def test_a_stale_approval_is_its_line(monkeypatch, plain_lines):
    async def fake_approve(**kw):
        return {"outcome": "refused", "code": "approval_stale",
                "message": "This approval no longer matches the tool or the connection; ask again."}
    monkeypatch.setattr(connector_approval.broker_client, "broker_approve", fake_approve)
    monkeypatch.setattr(tc, "allow_always_now", lambda *a: pytest.fail("a refused card sets no policy"))
    event = await connector_approval.decide(tool_ctx(_click("approve_always")))
    assert event.content.parts[0].text == "Not done: This approval no longer matches the tool or the connection; ask again."


def test_the_click_request_shape():
    from pydantic import ValidationError

    from app.schemas.session import SendMessageRequest

    ok = SendMessageRequest(message="Approve", intent="connector_approval", offer_id="p-1",
                            connector_decision="approve_always")
    assert ok.connector_decision == "approve_always"
    for bad in ({"intent": "connector_approval", "offer_id": "p-1"},
                {"intent": "connector_approval", "connector_decision": "approve"},
                {"connector_decision": "deny"}):
        with pytest.raises(ValidationError):
            SendMessageRequest(message="x", **bad)
    old = SendMessageRequest(message="x", connector_ids=[A])  # an old client's field: ignored, never stored
    assert "connector_ids" not in old.model_fields_set and not hasattr(old, "connector_ids")
