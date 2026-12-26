"""The consultant's per-turn block keeps its place for every model call of a turn.

Claude on the Anthropic API binds a thinking block to the conversation before it: a
tool round's follow-up call that changes that conversation is refused with 400
"Invalid `signature` in `thinking` block. The block is bound to a different
conversation". ADK's own ``instruction=`` placement moved the block behind the tool
result on the follow-up call; `anchored_turn_instruction` keeps it where the first
call had it. Fakes only: no model is called.
"""

from types import SimpleNamespace

import pytest
from google.adk.models.llm_request import LlmRequest
from google.genai import types

from app.agents.shared.turn_instruction import anchored_turn_instruction, turn_anchor_index

#: The chat's graph runs on a catalogue row.
pytestmark = pytest.mark.usefixtures("model_rows")

TURN_TEXT = "## Current date and time\n2026-11-17 15:00 (UTC)\nCreator: Bob"


def _user(text):
    return types.Content(role="user", parts=[types.Part(text=text)])


def _model_tool_call(name="get_my_posts"):
    """A model reply that thought, then called a tool (thinking block + tool_use)."""
    return types.Content(
        role="model",
        parts=[
            types.Part(text="I'll read their posts.", thought=True, thought_signature=b"sig"),
            types.Part(function_call=types.FunctionCall(id="toolu_1", name=name, args={})),
        ],
    )


def _tool_result(name="get_my_posts"):
    return types.Content(
        role="user",
        parts=[
            types.Part(
                function_response=types.FunctionResponse(
                    id="toolu_1", name=name, response={"posts": ["Launched v2"]}
                )
            )
        ],
    )


def _first_call():
    return [_user("What did I post recently?")]


def _follow_up(first_call_contents):
    """The tool round's next request: the first call's conversation (without the
    transient turn block), the model's thinking + tool call, the tool result."""
    return [*first_call_contents, _model_tool_call(), _tool_result()]


async def _run_callback(contents, text=TURN_TEXT):
    request = LlmRequest(contents=list(contents))
    callback = anchored_turn_instruction(lambda ctx: text)
    assert await callback(callback_context=SimpleNamespace(state={}), llm_request=request) is None
    return request.contents


def _adk_placement(contents, block):
    """Where ADK 2.14 itself puts a dynamic instruction with a text static_instruction."""
    request = LlmRequest(contents=list(contents))
    request._insert_transient_user_content([block])
    return request.contents


def _is_turn_block(content):
    return content.role == "user" and TURN_TEXT in (content.parts[0].text or "")


# --------------------------------------------------------------------------- #
# The anchor
# --------------------------------------------------------------------------- #
def test_the_anchor_is_the_start_of_the_latest_batch_of_the_users_own_messages():
    u1, m1, u2, u3 = _user("a"), types.Content(role="model", parts=[types.Part(text="b")]), _user("c"), _user("d")
    assert turn_anchor_index([u1]) == 0
    assert turn_anchor_index([u1, m1, u2]) == 2
    assert turn_anchor_index([u1, m1, u2, u3]) == 2
    # A tool round (model calls, tool results) after the user's message is skipped.
    assert turn_anchor_index([u2, _model_tool_call(), _tool_result()]) == 0
    assert turn_anchor_index(
        [u1, m1, u2, _model_tool_call(), _tool_result(), _model_tool_call(), _tool_result()]
    ) == 2
    assert turn_anchor_index([]) == 0
    assert turn_anchor_index([_model_tool_call(), _tool_result()]) == 0


async def test_a_first_call_is_built_exactly_as_adk_builds_it():
    """No tool round yet: the block lands where ADK's own placement put it, so the
    first call's prompt (and its prompt-cache prefix) is unchanged by the fix."""
    for contents in (_first_call(), [_user("a"), types.Content(role="model", parts=[types.Part(text="b")]), _user("c")]):
        ours = await _run_callback(contents)
        block = next(c for c in ours if _is_turn_block(c))
        assert ours == _adk_placement(contents, block)


# --------------------------------------------------------------------------- #
# The defect
# --------------------------------------------------------------------------- #
async def test_the_follow_up_call_replays_the_thinking_block_after_the_same_conversation():
    """The whole first call is a prefix of the follow-up call, so the thinking block
    the follow-up replays sits after exactly the content it was created after."""
    first = await _run_callback(_first_call())
    follow_up = await _run_callback(_follow_up(_first_call()))
    assert follow_up[: len(first)] == first
    thinking_at = next(i for i, c in enumerate(follow_up) if c.role == "model")
    assert follow_up[:thinking_at] == first
    assert sum(_is_turn_block(c) for c in follow_up) == 1


async def test_adk_alone_moves_the_block_behind_the_tool_result():
    """Why the callback exists: ADK 2.14 puts the block after the tool result on the
    follow-up call, so the conversation before the thinking block differs from the
    first call's. If ADK stops doing this, `anchored_turn_instruction` can go."""
    first = await _run_callback(_first_call())
    block = next(c for c in first if _is_turn_block(c))
    adk_follow_up = _adk_placement(_follow_up(_first_call()), block)
    assert _is_turn_block(adk_follow_up[-1])
    thinking_at = next(i for i, c in enumerate(adk_follow_up) if c.role == "model")
    assert adk_follow_up[:thinking_at] != first


# --------------------------------------------------------------------------- #
# The block itself
# --------------------------------------------------------------------------- #
async def test_the_block_is_labelled_as_an_instruction_not_a_user_turn():
    contents = await _run_callback(_first_call())
    text = contents[0].parts[0].text
    assert contents[0].role == "user"
    assert "<<<BEGIN_SYSTEM_INSTRUCTION>>>" in text and "<<<END_SYSTEM_INSTRUCTION>>>" in text
    assert TURN_TEXT in text


async def test_an_async_builder_works_and_an_empty_block_adds_nothing():
    async def build(ctx):
        return TURN_TEXT

    request = LlmRequest(contents=_first_call())
    await anchored_turn_instruction(build)(callback_context=SimpleNamespace(state={}), llm_request=request)
    assert _is_turn_block(request.contents[0])

    assert await _run_callback(_first_call(), text="") == _first_call()


def test_the_consultant_sends_its_turn_block_through_the_anchored_callback():
    """The consultant is the one tool-using agent: its per-turn block must not go
    through ADK's ``instruction=`` (which moves it), only the callback."""
    from app.agents.graph.consultant import create_consultant_agent

    agent = create_consultant_agent(None)
    assert not agent.instruction
    assert any(
        callback.__qualname__.startswith("anchored_turn_instruction")
        for callback in agent.canonical_before_model_callbacks
    )


async def test_a_turns_block_keeps_its_first_words_while_a_tool_changes_what_it_is_built_from():
    """A link read mid-turn becomes the chat's source: a block built anew would change what Claude's
    thinking was created after, and the follow-up call is refused."""
    state = {"facts": "before"}
    insert = anchored_turn_instruction(lambda _context: state["facts"])

    async def sent(invocation):
        request = LlmRequest(contents=[_user("read it")])
        await insert(SimpleNamespace(invocation_id=invocation, agent_name="chat_agent"), request)
        return request.contents[0].parts[0].text

    first = await sent("turn-1")
    state["facts"] = "after"
    assert "before" in first and await sent("turn-1") == first
    assert "after" in await sent("turn-2")
