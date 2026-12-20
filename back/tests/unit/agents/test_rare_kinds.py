"""``apply_actions``' rare kinds carry their fields only in a chat that loaded them."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from google.adk.models.llm_request import LlmRequest
from google.genai import types

from app.agents.graph.agent_v2 import tools
from app.agents.graph.agent_v2.actions import ACTION_KINDS, batch_schema
from app.agents.graph.agent_v2.apply_tool import (
    BATCH_KEY, ERROR_ROUNDS_KEY, TOOL_NAME, ApplyActionsTool, apply_actions, batch_accepted,
)
from app.agents.graph.agent_v2.rare_kinds import LOADED_KEY, MANAGE, MANAGE_OPEN_OPS, RARE, schema_for

pytestmark = pytest.mark.unit


def _options(schema: dict) -> dict[str, dict]:
    return {o["properties"]["kind"]["enum"][0]: o for o in schema["items"]["anyOf"]
            if len(o["properties"]["kind"]["enum"]) == 1 and len(o["properties"]) > 1}


def _ctx(state: dict) -> SimpleNamespace:
    return SimpleNamespace(state=state, invocation_id="i1", function_call_id="c1", session=SimpleNamespace(events=[]))


def _call(ctx, *actions: dict) -> dict:
    return asyncio.run(apply_actions(ctx, actions=list(actions), message="On it.", reply_language="English"))


def _sent(state: dict) -> dict:
    """The declaration one model call of a chat in ``state`` carries."""
    request = LlmRequest(config=types.GenerateContentConfig())
    asyncio.run(ApplyActionsTool().process_llm_request(tool_context=_ctx(state), llm_request=request))
    declared = [d for t in request.config.tools for d in t.function_declarations]
    assert [d.name for d in declared] == [TOOL_NAME] and TOOL_NAME in request.tools_dict
    return declared[0].parameters_json_schema["properties"]["actions"]


def test_every_kind_is_named_in_every_call_and_loaded_whole_once_needed():
    lean = _sent({})
    named = {k for o in lean["items"]["anyOf"] for k in o["properties"]["kind"]["enum"]}
    assert named == set(ACTION_KINDS) and not set(RARE) & set(_options(lean))
    note = lean["items"]["anyOf"][-1]
    assert all(f"{kind}: " in note["description"] for kind in RARE)
    whole = _options(batch_schema())
    everything = _options(_sent({LOADED_KEY: [*RARE, MANAGE]}))
    assert everything == whole
    feed = _options(_sent({LOADED_KEY: ["feed"]}))
    assert feed["feed"] == whole["feed"] and "label" not in feed


def test_the_common_kinds_are_as_they_were_and_manage_keeps_its_post_ops():
    lean, whole = _options(schema_for()), _options(batch_schema())
    assert {k: v for k, v in lean.items() if k != MANAGE} == {
        k: v for k, v in whole.items() if k not in RARE and k != MANAGE}
    assert set(lean[MANAGE]["properties"]) == {
        "kind", "op", "targets", "model_kind", "model"}  # 12-20: a model switch is asked for often, never after a load
    assert lean[MANAGE]["properties"]["op"] == whole[MANAGE]["properties"]["op"]
    assert MANAGE_OPEN_OPS < set(whole[MANAGE]["properties"]["op"]["enum"])
    assert all(op in whole[MANAGE]["description"] for op in whole[MANAGE]["properties"]["op"]["enum"])


def test_a_post_op_of_manage_needs_no_load_and_a_settings_op_does():
    state: dict = {"posts": [{"id": "p1", "post": "a"}]}
    assert _call(_ctx(state), {"kind": "manage", "op": "save_draft", "targets": ["1"]})["status"] == "ok"
    assert LOADED_KEY not in state
    state = {"posts": []}
    assert _call(_ctx(state), {"kind": "manage", "op": "save_element"})["kinds"] == ["manage"]
    assert state[LOADED_KEY] == ["manage"]


@pytest.mark.parametrize("part, kind", [("labels", "label"), ("notifications", "notifications"), ("feeds", "feed")])
def test_the_read_before_a_change_loads_its_fields(part, kind):
    state: dict = {}
    asyncio.run(tools.get_my_settings(_ctx(state), part=part))
    assert state[LOADED_KEY] == [kind]


def test_the_chat_pays_for_what_it_loads():
    size = lambda loaded: len(json.dumps(schema_for(frozenset(loaded))))  # noqa: E731
    assert size([]) < size(["feed"]) < size(["feed", MANAGE]) and size([*RARE, MANAGE]) - size([]) > 10_000
