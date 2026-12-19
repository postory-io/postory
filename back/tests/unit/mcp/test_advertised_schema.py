"""The advertised input schema has no nullable ``anyOf``; validation still takes ``null``.

Make.com's MCP Client renders a nullable ``anyOf`` as a text field and sent
``update_draft`` its ``parts`` as a JSON string (``mcp/advertised_schema.py``).
The collapse is advertised only: Make sends ``null`` for every empty field, so
both validators that see a call — ours (``input_validation``) and fastmcp's
``TypeAdapter`` over the signature — must still accept it.
"""
from __future__ import annotations

import functools

import pytest
from fastmcp.exceptions import ValidationError as McpValidationError

from app.mcp.advertised_schema import advertised
from app.mcp.input_validation import validate_tool_arguments
from app.mcp.registry import TOOL_MANIFEST
from app.mcp.server import mcp

POST_ID = "00000105-0000-4000-8000-000000000105"


async def _wire_schema(name: str) -> dict:
    tool = await mcp.get_tool(name)
    return tool.to_mcp_tool().model_dump(mode="json", exclude_none=True, by_alias=True)["inputSchema"]


def _nullable_anyofs(node, path="") -> list[str]:
    if isinstance(node, list):
        return [hit for i, item in enumerate(node) for hit in _nullable_anyofs(item, f"{path}[{i}]")]
    if not isinstance(node, dict):
        return []
    hits = []
    branches = node.get("anyOf")
    if isinstance(branches, list) and {"type": "null"} in branches and len(branches) == 2:
        hits.append(path)
    return hits + [hit for key, value in node.items() for hit in _nullable_anyofs(value, f"{path}.{key}")]


async def test_update_draft_parts_is_a_plain_array():
    props = (await _wire_schema("update_draft"))["properties"]
    parts = props["parts"]
    assert parts["type"] == "array"
    assert "anyOf" not in parts and "default" not in parts
    assert parts["maxItems"] == 25 and parts["items"]
    assert props["share_with_followers"] == {"type": "boolean"}


async def test_no_tool_advertises_a_nullable_anyof():
    offenders = {
        tool.name: hits
        for tool in await mcp.list_tools()
        if (hits := _nullable_anyofs(await _wire_schema(tool.name)))
    }
    assert not offenders, offenders


def test_collapse_keeps_own_keywords_and_leaves_unions_alone():
    nullable = {"anyOf": [{"type": "integer", "maximum": 5}, {"type": "null"}],
                "default": None, "description": "d"}
    assert advertised(nullable) == {"type": "integer", "maximum": 5, "description": "d"}
    kept_default = {"anyOf": [{"type": "integer"}, {"type": "null"}], "default": 30}
    assert advertised(kept_default) == {"type": "integer", "default": 30}
    union = {"anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}], "default": None}
    assert advertised(union) == union


async def test_no_optional_list_needs_an_item():
    """Make does not save a module whose optional list is empty when it does."""
    offenders = []
    for tool in await mcp.list_tools():
        schema = await _wire_schema(tool.name)
        required = schema.get("required", [])
        offenders += [f"{tool.name}.{name}" for name, prop in schema.get("properties", {}).items()
                      if name not in required and prop.get("minItems")]
    assert not offenders, offenders


NULL_CALLS = [
    {"post_id": POST_ID},
    {"post_id": POST_ID, "parts": None},
    {"post_id": POST_ID, "share_with_followers": None},
    {"post_id": POST_ID, "parts": None, "connection_id": None, "community_id": None,
     "share_with_followers": None, "event_date": None, "reply_to": None},
]


@pytest.mark.parametrize("arguments", NULL_CALLS)
def test_our_prevalidator_still_takes_null(arguments):
    validate_tool_arguments("update_draft", arguments)


def test_our_prevalidator_is_not_vacuous():
    with pytest.raises(McpValidationError):
        validate_tool_arguments("update_draft", {"post_id": POST_ID, "parts": "[{}]"})


@pytest.mark.parametrize("arguments", NULL_CALLS)
async def test_fastmcp_validation_still_takes_null(arguments):
    """fastmcp's own ``Tool.run`` path, body swapped for a recorder with the
    same signature: it validates against the signature, not the schema."""
    seen = {}

    @functools.wraps(TOOL_MANIFEST["update_draft"].fn)
    async def body(**kwargs):
        seen.update(kwargs)
        return {}

    tool = (await mcp.get_tool("update_draft")).model_copy(update={"fn": body})
    await tool.run(arguments)
    assert seen["post_id"] == POST_ID
    assert all(seen.get(key) is None for key in arguments if key != "post_id")


async def test_fastmcp_validation_is_not_vacuous():
    @functools.wraps(TOOL_MANIFEST["update_draft"].fn)
    async def body(**kwargs):
        raise AssertionError("the body must not run on a bad call")

    tool = (await mcp.get_tool("update_draft")).model_copy(update={"fn": body})
    with pytest.raises(McpValidationError):
        await tool.run({"post_id": POST_ID, "parts": "[{}]"})
