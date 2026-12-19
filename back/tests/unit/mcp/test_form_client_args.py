"""Arguments as a form client (Make, Zapier) sends them, through the SERVER.

``mcp/form_args.py``: a container param sent as a JSON string is decoded before
both validators, and a leftover field of a previously chosen tool is dropped
(empty, or on a read-only tool) or refused by name (on a write). Every call
here goes through ``mcp.call_tool``, so the middleware, fastmcp's own
validation and the tool all run.
"""
from __future__ import annotations

import json

import pytest
from fastmcp.exceptions import ToolError, ValidationError as McpValidationError

from app.mcp import form_args
from app.mcp.registry import TOOL_MANIFEST
from app.mcp.server import mcp
from app.models.post import Post
from app.models.post_segment import PostSegment
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._publish_support import solo  # noqa: F401

pytestmark = pytest.mark.db


def _body(result) -> dict:
    return json.loads(result.content[0].text)


def _refusal(raised) -> dict:
    return json.loads(str(raised.value))


def _ids(db) -> set:
    db.expire_all()
    return {row.id for row in db.query(Post.id)}


def _drafts(db) -> int:
    return len(_ids(db))


def _new_texts(db, before: set) -> list[str]:
    """The parts of the one draft written since ``before``."""
    (post_id,) = _ids(db) - before
    post = db.get(Post, post_id)  # part 1 is the post's own content, the rest segments
    rows = db.query(PostSegment).filter(PostSegment.post_id == post_id)
    return [post.content] + [row.content for row in rows.order_by(PostSegment.position)]


async def test_parts_sent_as_a_json_string_reach_the_tool_as_a_list(db, fake_redis, solo):
    before = _ids(db)
    sent = json.dumps([{"text": "first"}, {"text": "second"}])
    await mcp.call_tool("create_draft", {"parts": sent})
    assert _new_texts(db, before) == ["first", "second"]


async def test_json_that_does_not_parse_is_refused_and_says_why(db, fake_redis, solo):
    before = _drafts(db)
    with pytest.raises((ToolError, McpValidationError)) as raised:
        await mcp.call_tool("create_draft", {"parts": '[{"text": "he said "first" to me"}]'})
    body = _refusal(raised)
    assert body["issues"] == [{"field": "parts", "code": "list_type"}]
    assert "`parts` must be an array" in body["message"] and 'written \\"' in body["message"]
    assert "first" not in str(raised.value)
    assert _drafts(db) == before


@pytest.mark.parametrize("sent, texts", [
    ("Our launch, today.\n\nHe said \"wow\"", ["Our launch, today.\n\nHe said \"wow\""]),
    ("[New] our post", ["[New] our post"]),
    ('[{"text": "line one\nline two"}]', ["line one\nline two"]),
])
async def test_a_post_typed_into_the_parts_field_is_one_part(db, fake_redis, solo, sent, texts):
    """A sheet's cell mapped into Zapier's Parts (live 2026-12-12)."""
    before = _ids(db)
    await mcp.call_tool("create_draft", {"parts": sent})
    assert _new_texts(db, before) == texts


def test_ids_typed_with_commas_or_lines_are_a_list():
    fn = TOOL_MANIFEST["create_draft"].fn
    out = form_args.decode_containers(fn, {"connection_ids": "a, b\nc", "versions": "plain", "labels": "launch"})
    # A version needs its account: text alone is no version, left for validation.
    assert out == {"connection_ids": ["a", "b", "c"], "versions": "plain", "labels": ["launch"]}


async def test_an_empty_form_field_is_a_field_not_filled_in(db, fake_redis, solo):
    """Make's Create draft with nothing in `posts` (live 2026-12-12)."""
    before = _ids(db)
    await mcp.call_tool("create_draft", {
        "parts": [{"text": "hello"}], "posts": [], "versions": "", "scheduled_at": "",
    })
    assert _new_texts(db, before) == ["hello"]
    _body(await mcp.call_tool("list_drafts", {"limit": ""}))


def test_an_empty_value_the_tool_needs_or_accepts_stays():
    fn = TOOL_MANIFEST["update_draft"].fn
    sent = {"post_id": "x", "parts": [], "versions": [{"connection_id": "y", "parts": []}], "labels": []}
    out = form_args.drop_refused_empties(fn, sent)
    assert "parts" not in out and out["labels"] == []  # [] clears the labels
    assert sent["parts"] == []  # what was sent is not changed
    create = TOOL_MANIFEST["update_webhook"].fn
    assert form_args.drop_refused_empties(create, {"webhook_id": "x", "events": []}) == {"webhook_id": "x"}


@pytest.mark.parametrize("tool, sent, says", [
    ("list_drafts", {"limit": "many"}, "`limit` must be a whole number."),
    ("get_draft", {}, "`post_id` is required."),
])
async def test_a_refused_argument_is_named_with_what_it_takes(db, fake_redis, solo, tool, sent, says):
    with pytest.raises((ToolError, McpValidationError)) as raised:
        await mcp.call_tool(tool, sent)
    assert _refusal(raised)["message"] == says


def test_only_container_params_are_decoded():
    fn = TOOL_MANIFEST["create_draft"].fn
    out = form_args.decode_containers(fn, {"parts": '{"text": "x"}', "connection_id": "[1]"})
    # An object is not an array: left as sent, for validation to refuse.
    assert out == {"parts": '{"text": "x"}', "connection_id": "[1]"}


async def test_empty_leftover_fields_are_dropped_on_any_tool(db, fake_redis, solo):
    before = _ids(db)
    body = _body(await mcp.call_tool(
        "create_draft", {"parts": [{"text": "hello"}], "days": None, "cursor": ""},
    ))
    assert _new_texts(db, before) == ["hello"]
    assert "ignored_fields" not in body


async def test_a_read_tool_ignores_another_tools_field_and_says_so(db, fake_redis, solo):
    body = _body(await mcp.call_tool("list_drafts", {"parts": '[{"text": "left over"}]'}))
    assert body["ignored_fields"] == ["parts"]
    assert "left over" not in json.dumps(body)


async def test_a_write_tool_refuses_another_tools_field_by_name(db, fake_redis, solo):
    before = _drafts(db)
    with pytest.raises((ToolError, McpValidationError)) as raised:
        await mcp.call_tool("create_draft", {"parts": [{"text": "hello"}], "days": 7})
    body = _refusal(raised)
    assert body["issues"] == [{"field": "days", "code": "not_a_parameter"}]
    assert "`days` belongs to another tool" in body["message"]
    assert _drafts(db) == before


async def test_a_bare_text_makes_a_one_part_draft(db, fake_redis, solo):
    before = _drafts(db)
    body = _body(await mcp.call_tool("create_draft", {"text": "hello"}))
    assert len(body["draft"]["parts"]) == 1 and body["draft"]["parts"][0]["chars"] == 5
    assert _drafts(db) == before + 1


async def test_a_top_level_text_on_an_edit_is_told_where_text_goes(db, fake_redis, solo):
    before = _drafts(db)
    with pytest.raises((ToolError, McpValidationError)) as raised:
        await mcp.call_tool("update_draft", {"post_id": "p1", "text": "hello"})
    body = _refusal(raised)
    assert body["issues"] == [{"field": "text", "code": "not_a_parameter"}]
    assert 'goes in `parts`: [{"text": "…"}]' in body["message"]
    assert _drafts(db) == before


async def test_a_name_no_tool_declares_stays_unknown_and_unechoed(db, fake_redis, solo):
    with pytest.raises((ToolError, McpValidationError)) as raised:
        await mcp.call_tool("list_drafts", {"zz_private_name": 1})
    body = _refusal(raised)
    assert body["issues"] == [{"field": "unknown_field", "code": "extra_forbidden"}]
    assert "zz_private_name" not in str(raised.value)


@pytest.mark.parametrize("tool", ["list_posts", "list_scheduled", "start_import", "schedule_draft"])
def test_account_id_is_the_connection_id_it_means(tool):
    assert form_args.normalize(tool, {"account_id": "a1"}) == ({"connection_id": "a1"}, ())
    assert form_args.normalize(tool, {"account_id": "a1", "connection_id": None})[0] == {"connection_id": "a1"}
    # Two accounts named: neither is picked, validation refuses the call.
    both = {"account_id": "a1", "connection_id": "b2"}
    assert form_args.normalize(tool, both)[0] == both


def test_account_id_stays_unknown_where_no_one_account_is_taken():
    assert form_args.normalize("list_media_library", {"account_id": "a1"})[0] == {"account_id": "a1"}


@pytest.mark.parametrize("tool", ["attach_media_from_url", "schedule_draft", "get_draft", "update_draft"])
def test_draft_id_is_the_post_id_it_means(tool):
    assert form_args.normalize(tool, {"draft_id": "p1"})[0] == {"post_id": "p1"}
    both = {"draft_id": "p1", "post_id": "p2"}
    assert form_args.normalize(tool, both)[0] == both


def test_create_draft_takes_a_bare_text_as_its_one_part():
    sent = {"text": "Hello", "connection_id": "a1"}
    assert form_args.normalize("create_draft", sent)[0] == {"parts": [{"text": "Hello"}], "connection_id": "a1"}
    # Beside parts (a form's leftover) or on an edit, where parts replaces them all, it is still refused.
    for tool, arguments in (
        ("create_draft", {"text": "Hello", "parts": [{"text": "x"}]}),
        ("update_draft", {"text": "Hello", "post_id": "p1"}),
    ):
        with pytest.raises(McpValidationError):
            form_args.normalize(tool, arguments)


def test_a_call_sent_whole_as_name_and_arguments_is_its_arguments():
    """A custom client on a key sent the tools/call body as the arguments (call 5519)."""
    inner = {"parts": [{"text": "Hello"}], "connection_ids": ["a1"]}
    assert form_args.normalize("create_draft", {"name": "create_draft", "arguments": inner})[0] == inner
    # Another tool's name, or more beside the two keys: left as sent, so it is refused as before.
    for sent in (
        {"name": "update_draft", "arguments": inner},
        {"name": "create_draft", "arguments": inner, "parts": [{"text": "x"}]},
    ):
        with pytest.raises(McpValidationError):
            form_args.normalize("create_draft", sent)


async def test_a_read_by_account_id_answers_for_that_account(db, fake_redis, solo):
    accounts = _body(await mcp.call_tool("list_accounts", {}))["accounts"]
    named = accounts[0]["connection_id"]
    body = _body(await mcp.call_tool("list_scheduled", {"account_id": named}))
    assert body["account"]["id"] == named


async def test_create_draft_does_not_advertise_reply_to_and_still_answers_it(db, fake_redis, solo):
    schema = (await mcp.get_tool("create_draft")).to_mcp_tool().input_schema
    assert "reply_to" not in schema["properties"]
    with pytest.raises(ToolError) as raised:
        await mcp.call_tool("create_draft", {"parts": [{"text": "x"}], "reply_to": "5001"})
    assert _refusal(raised)["code"] == "parameter_retired"
