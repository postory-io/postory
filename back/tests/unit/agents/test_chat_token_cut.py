"""(the chat token cut): what each cut keeps whole.

- a long stored source is named on a later call, its text read back by ``read_link`` (no fetch); a short one,
  one read this turn, or one ``read_link`` would fetch again stays as it was;
- an earlier ``get_postory_help`` result is not replayed (the tool gives it again);
- Postory's relayed lines lose ADK's "another agent" preamble; a relayed tool round keeps it;
- every OpenRouter call inside a turn carries the chat's session id, its own body extras kept; none elsewhere;
- the declarations carry no pydantic titles, a parameter named ``title`` kept;
- comments under one post carry its text once; ``get_my_posts`` echoes nothing of its call.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from google.adk.models.llm_request import LlmRequest
from google.genai import types

pytestmark = pytest.mark.unit

URL = "https://example.com/article"


def _state(content: str, *, v: int | None = None, source_type: str = "article") -> dict:
    from app.agents.tools.link_tools.extract import PARSED_META_KEY, _reader_version

    return {"_parsed_url": URL, "_parsed_content": content,
            PARSED_META_KEY: {"v": _reader_version(source_type) if v is None else v, "source_type": source_type,
                              "original_length": len(content), "cleaned_length": len(content), "condensed": False}}


def test_a_long_rereadable_source_is_named_and_a_short_or_stale_one_stays_whole():
    from app.agents.graph.agent_v2.prompt import source_facts
    from app.agents.graph.pipeline.chat_source import SOURCE_INLINE_CHARS, SOURCE_REREAD_LINE

    long_text = "fact " * (SOURCE_INLINE_CHARS // 4) + "LASTFACT"
    named = source_facts(SimpleNamespace(state=_state(long_text), invocation_id="t"))
    assert URL in named and SOURCE_REREAD_LINE in named and "LASTFACT" not in named
    short = source_facts(SimpleNamespace(state=_state("a short pasted passage"), invocation_id="t"))
    assert "a short pasted passage" in short
    # An older reader's text: read_link would fetch again, so the text stays.
    stale = source_facts(SimpleNamespace(state=_state(long_text, v=1), invocation_id="t"))
    assert "LASTFACT" in stale
    # A passage shared from the browser is stored under its page's URL but is not that page.
    from app.agents.shared.browser_capture import SELECTION_SOURCE_TYPE

    picked = source_facts(SimpleNamespace(state=_state(long_text, source_type=SELECTION_SOURCE_TYPE),
                                          invocation_id="t"))
    assert "LASTFACT" in picked


def test_read_this_turn_the_source_is_in_the_tool_result_only():
    from app.agents.graph.agent_v2.prompt import source_facts
    from app.agents.graph.agent_v2.tools import LINK_READ_KEY

    state = {**_state("fact " * 1000), LINK_READ_KEY: {"turn": "inv-1", "url": URL}}
    assert source_facts(SimpleNamespace(state=state, invocation_id="inv-1")) == ""


def test_an_earlier_help_read_is_not_replayed():
    from app.agents.graph.agent_v2.history import _data_note

    note = _data_note(types.FunctionResponse(name="get_postory_help",
                                             response={"success": True, "facts": "PRICING " * 500}))
    assert "PRICING" not in note.text and "get_postory_help gives it again" in note.text
    kept = _data_note(types.FunctionResponse(name="find_calendar_posts", response={"posts": [{"ref": "cal:1"}]}))
    assert '"ref":"cal:1"' in kept.text  # compact JSON, the data kept


def _relayed(*parts: types.Part) -> types.Content:
    from google.adk.flows.llm_flows.context._fencing import OTHER_AGENT_CONTEXT_PREAMBLE

    return types.Content(role="user", parts=[types.Part(text=OTHER_AGENT_CONTEXT_PREAMBLE), *parts])


def test_postory_lines_lose_the_preamble_and_a_relayed_tool_round_keeps_it():
    from google.adk.flows.llm_flows.context._fencing import (
        OTHER_AGENT_CONTEXT_PREAMBLE,
        quote_untrusted,
    )

    from app.agents.graph.agent_v2.legacy_history import POSTORY_TAG, present_postory_lines

    said = _relayed(types.Part(text=f"[agent_wf] said:\n{quote_untrusted('Saved to drafts.')}"))
    tool = _relayed(types.Part(text=f"[consultant] said:\n{quote_untrusted('Here.')}"),
                    types.Part(text=f"[consultant] `web_search` tool returned result:\n{quote_untrusted('{}')}"))
    own = types.Content(role="user", parts=[types.Part(text="[agent_wf] said: my own words")])
    request = LlmRequest(contents=[said, tool, own])
    present_postory_lines(None, request)
    assert [p.text for p in request.contents[0].parts] == [f"{POSTORY_TAG}Saved to drafts."]
    assert request.contents[1].parts[0].text == OTHER_AGENT_CONTEXT_PREAMBLE
    assert request.contents[2].parts[0].text == "[agent_wf] said: my own words"


def _route(model: str, **args):
    from google.adk.models.lite_llm import LiteLlm

    from app.agents.llm_routes import _Route

    return _Route(LiteLlm(model, **args), model)


def test_an_openrouter_call_in_a_turn_carries_the_session_id_and_keeps_its_effort():
    from app.agents.llm_routes import _with_session, openrouter_session

    request = LlmRequest(model="openrouter/google/gemini-4-hydrogen", contents=[])
    route = _route("openrouter/google/gemini-4-hydrogen", extra_body={"reasoning": {"effort": "low"}})
    assert _with_session(route, request) is request  # no turn: as it is
    with openrouter_session("sess-1"):
        sent = _with_session(route, request)
        anthropic = _with_session(_route("anthropic/claude-sonnet-5-5"), request)
    assert sent.config.http_options.extra_body == {"reasoning": {"effort": "low"}, "session_id": "sess-1"}
    assert request.config.http_options is None  # the caller's request untouched
    assert anthropic is request


def test_declarations_carry_no_titles_but_a_parameter_named_title_stays():
    from app.agents.graph.agent_v2.workflow import CHAT_AGENT_TOOLS, _untitled

    for tool in CHAT_AGENT_TOOLS:
        assert '"title"' not in tool._get_declaration().model_dump_json(exclude_none=True), tool.name
    schema = {"title": "P", "properties": {"title": {"title": "Title", "type": "string"}}}
    assert _untitled(schema) == {"properties": {"title": {"type": "string"}}}


def test_comments_under_one_post_carry_its_text_once():
    from app.agents.tools.reply_tools import _posts_once

    comments = [{"reply_to": "1", "on_your_post": "My post"}, {"reply_to": "2", "on_your_post": "My post"},
                {"reply_to": "3", "on_your_post": "Other"}, {"reply_to": "4", "on_your_post": None}]
    assert _posts_once(comments) == ["My post", "Other"]
    assert [c.get("on_your_post") for c in comments] == [1, 1, 2, None]


def test_get_my_posts_echoes_nothing_of_its_call():
    from app.agents.tools.historical_posts_tools import model_view

    out = model_view({"success": True, "mode": "recent", "count": 1, "platform": "x", "total_available": 9,
                      "metrics_available": True,
                      "posts": [{"post_text": "hi", "media_type": "TEXT", "metrics_available": True, "likes": 3},
                                {"post_text": "new", "media_type": "VIDEO", "metrics_available": False}]})
    assert out == {"success": True, "count": 1, "total_available": 9,
                   "posts": [{"post_text": "hi", "likes": 3},
                             {"post_text": "new", "media_type": "VIDEO", "metrics_available": False}]}
