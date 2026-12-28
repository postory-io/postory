"""A link reaches every network of the post, and a button keeps its name.

An internal chat: "Link to it at the end" for X, Threads and LinkedIn put the link in a second part, and LinkedIn,
which takes one part, went out without it. Now the ask is ``in_post``; and where the link has its own part by default, a
network that takes one part gets the post and the link as one post, by code and free, after an edit too.
"""

from __future__ import annotations

import pytest

from app.agents.graph.agent_v2.actions import CreateAction
from app.agents.graph.agent_v2.adapters import post_plan
from app.agents.graph.pipeline import post_runs
from app.agents.graph.pipeline.edit_versions import refresh_edited_versions
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.schemas import PostPlan, WriterOutput
from app.agents.graph.pipeline.video_offer_card import CONFIRM_LINE
from app.agents.graph.pipeline.versions import LINK_PART_KEY
from app.agents.graph.reply_language import GENERATE_SLOT
from app.services.sessions.accounts import NETWORK_VERSIONS_KEY
from app.services.sessions.action_cards import _outside_line
from tests.support.fakes.graph import FakeCtx
from tests.test_graph_dispatch_node import _offline_batch_guard  # noqa: F401  (autouse: no embedding call)
from tests.unit.agents.test_char_limit_fit import _pending, _pinned_model_config  # noqa: F401
from tests.unit.agents.test_kept_whole import BS, LI, X, _state
from tests.unit.agents.test_saved_entry_and_network_edit import _never, _no_style

URL = "https://example.com/product"
POST = "The new kiln is here."


async def _write(monkeypatch, *accounts, text=POST, in_post=False, parts=None):
    async def writer(*_a):
        return WriterOutput(text=text, parts=parts, link_reply=None if in_post else URL, link_purpose="requested")

    monkeypatch.setattr(post_runs, "run_writer_attempt", writer)
    state = _state(*accounts, message="Write it, with the link at the end")
    norm = normalize_plan(state, PostPlan(**post_plan(state, CreateAction(
        kind="create", brief="The new kiln.", thread_parts=0 if parts else None, link="in_post" if in_post else "include"))))
    result = await post_runs.run_one_post(FakeCtx(state), "sonnet", "BRIEF", norm, 0)
    assert result["success"] and LINK_PART_KEY not in result
    [post] = _pending(state)
    return state, norm, result, post


async def test_a_link_in_its_own_part_goes_into_the_one_part_networks_post(monkeypatch):
    state, _norm, result, post = await _write(monkeypatch, X, LI, BS)
    assert post["parts"] == [POST, URL]
    assert post["per_connection_settings"][LI]["parts_override"] == [f"{POST}\n\n{URL}"]
    assert "parts_override" not in post["per_connection_settings"].get(BS, {})  # it takes the two parts
    assert "versions_note" not in result and not state.get(NETWORK_VERSIONS_KEY)  # nothing lost, nothing charged


async def test_a_thread_still_goes_there_with_part_one_and_says_so(monkeypatch):
    _state_, _norm, result, post = await _write(monkeypatch, X, LI, parts=[POST, "It fires at 1,280 degrees."])
    assert "parts_override" not in post["per_connection_settings"].get(LI, {})
    assert "only part 1 goes out there" in result["versions_note"]


async def test_the_joined_post_follows_an_edit_by_code(monkeypatch):
    state, _norm, _result, post = await _write(monkeypatch, X, LI)
    state.pop(next(k for k in state if str(k).startswith("_pending_post:")))
    state["posts"] = [{**post, "model": "sonnet"}]
    state[f"_pending_update:{post['id']}"] = {
        "post_id": post["id"], "content": "The kiln is in.", "parts": ["The kiln is in.", URL]}
    assert await refresh_edited_versions(FakeCtx(state), write=_never, style=_no_style) == []
    settings = state[f"_pending_update:{post['id']}"]["per_connection_settings"]
    assert settings[LI]["parts_override"] == [f"The kiln is in.\n\n{URL}"]


async def test_a_link_asked_for_in_the_post_stays_in_its_text(monkeypatch):
    text = f"{POST}\n\n{URL}"
    _state_, norm, _result, post = await _write(monkeypatch, X, LI, text=text, in_post=True)
    assert (norm.link_in_post, norm.link_request, norm.link_reply) == (True, "include", False)
    assert post["post"] == text and not post.get("parts")


@pytest.mark.parametrize("locale, label", [("en", "Generate"), ("uk", "«Згенерувати»")])
def test_the_composers_offer_names_its_button_as_the_card_shows_it(locale, label):
    from types import SimpleNamespace

    from app.agents.shared.constants import UI_LOCALE_KEY

    card = SimpleNamespace(kind="video_offer", video=SimpleNamespace(confirm=True))
    assert _outside_line([card], {UI_LOCALE_KEY: locale}) == CONFIRM_LINE.replace(GENERATE_SLOT, label)


@pytest.mark.parametrize("kept, lang", [("Ukrainian", "Ukrainian"), (None, "English")])
def test_a_quick_actions_ready_line_keeps_the_chats_language(kept, lang):
    """The Hook's English sentence in a Ukrainian chat; a chat with no language yet takes the model's read."""
    from app.agents.graph.agent_v2.apply_tool import _set_languages
    from app.agents.graph.agent_v2.prompt import creator_block
    from app.agents.graph.reply_language import REPLY_LANGUAGE_KEY
    from app.agents.shared.constants import RECREATE_INTENT, TURN_INTENT_KEY, TURN_READY_TEXT_KEY

    state = {TURN_READY_TEXT_KEY: True, **({REPLY_LANGUAGE_KEY: kept} if kept else {})}
    assert ("answer in Ukrainian" in creator_block(state)) is bool(kept)
    assert "answer in" not in creator_block({**state, TURN_READY_TEXT_KEY: False})
    button = {**state, TURN_READY_TEXT_KEY: False, TURN_INTENT_KEY: RECREATE_INTENT}  # its label too
    assert ("answer in Ukrainian" in creator_block(button)) is bool(kept)
    _set_languages(state, "English", "")
    assert state[REPLY_LANGUAGE_KEY] == lang
