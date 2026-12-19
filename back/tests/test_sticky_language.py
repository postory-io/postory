"""A reply says when an earlier turn's language wrote the posts,
and a hand-off never names the internal "writer".

A language named once ("…in Spanish") stays the chat's output language; a later
ask typed in English came back in Spanish with nothing saying why. The planner
names that language on the plan (``sticky_language``), dispatch carries it, and
create finalize adds one line naming it and how to switch.
"""

import asyncio
from types import SimpleNamespace

import pytest

from app.agents.graph.finalize import create_finalize_node
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.graph.reply_language import REPLY_LANGUAGE_KEY, TURN_LANGUAGE_KEY
from app.agents.shared.constants import UI_LOCALE_KEY
from app.agents.tools.handoff import hand_off_to_writer

from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.llm import FakeOpenRouterClient, install_fake_openrouter


def _state(**extra):
    state = {
        "mode": {"name": "Auto", "slug": "auto"}, "posts": [], "language": [],
        "_chat_output_language": "Spanish", "_turn_message": "write 1 post about tea",
        TURN_LANGUAGE_KEY: "English", REPLY_LANGUAGE_KEY: "English",
    }
    state.update(extra)
    return state


class TestPlannerNamesTheStickyLanguage:
    def test_an_earlier_language_writing_an_english_ask_is_named(self):
        norm = normalize_plan(_state(), PostPlan(brief="tea", count=1, count_explicit=True))
        assert norm.languages == ["Spanish"]
        assert norm.sticky_language == "Spanish"

    def test_the_planner_reading_the_earlier_wish_unquoted_is_named_too(self):
        norm = normalize_plan(_state(), PostPlan(brief="tea", output_language="Spanish"))
        assert norm.sticky_language == "Spanish"

    def test_no_note_when_this_turn_names_the_language(self):
        state = _state(_turn_message="write 1 post about coffee in Spanish")
        norm = normalize_plan(state, PostPlan(
            brief="coffee", output_language="Spanish", output_language_quote="in Spanish",
        ))
        assert norm.languages == ["Spanish"]
        assert norm.sticky_language is None

    def test_no_note_when_this_turn_switches_back(self):
        state = _state(_turn_message="write 1 post about tea in English")
        norm = normalize_plan(state, PostPlan(
            brief="tea", output_language="English", output_language_quote="in English",
        ))
        assert norm.languages == ["English"]
        assert norm.sticky_language is None
        assert state["_chat_output_language"] == "English"

    def test_no_note_when_the_session_has_configured_languages(self):
        norm = normalize_plan(_state(language=[{"name": "Spanish"}]), PostPlan(brief="tea"))
        assert norm.languages == ["Spanish"]
        assert norm.sticky_language is None

    @pytest.mark.parametrize("turn_language", ["Spanish", "spanish", " SPANISH "])
    def test_no_note_when_the_turn_is_written_in_that_language(self, turn_language):
        norm = normalize_plan(_state(**{TURN_LANGUAGE_KEY: turn_language}), PostPlan(brief="té"))
        assert norm.sticky_language is None

    @pytest.mark.parametrize("turn_language", ["", None])
    def test_no_note_when_the_router_read_no_language_and_no_ui_locale(self, turn_language):
        norm = normalize_plan(_state(**{TURN_LANGUAGE_KEY: turn_language}), PostPlan(brief="x"))
        assert norm.languages == ["Spanish"]
        assert norm.sticky_language is None

    @pytest.mark.parametrize("ui_locale", ["en", "uk", "EN"])
    @pytest.mark.parametrize("turn_language", ["", None])
    def test_the_ui_language_stands_in_for_an_empty_router_read(self, turn_language, ui_locale):
        # The router read an English "write 1 post about tea" as uk/ru-shared
        # and wrote no language; the Spanish posts then came with no note.
        state = _state(**{TURN_LANGUAGE_KEY: turn_language, UI_LOCALE_KEY: ui_locale})
        norm = normalize_plan(state, PostPlan(brief="tea"))
        assert norm.sticky_language == "Spanish"

    @pytest.mark.parametrize("ui_locale", ["fr", "", None])
    def test_an_unknown_ui_locale_stands_in_for_nothing(self, ui_locale):
        state = _state(**{TURN_LANGUAGE_KEY: "", UI_LOCALE_KEY: ui_locale})
        assert normalize_plan(state, PostPlan(brief="tea")).sticky_language is None

    def test_no_note_when_the_ui_language_is_the_remembered_one(self):
        state = _state(**{
            TURN_LANGUAGE_KEY: "", UI_LOCALE_KEY: "uk", "_chat_output_language": "Ukrainian",
        })
        assert normalize_plan(state, PostPlan(brief="чай")).sticky_language is None

    def test_the_router_read_outranks_the_ui_language(self):
        # A Spanish command on the English UI with Spanish remembered: no note.
        state = _state(**{TURN_LANGUAGE_KEY: "Spanish", UI_LOCALE_KEY: "en"})
        assert normalize_plan(state, PostPlan(brief="té")).sticky_language is None

    def test_a_plain_ukrainian_create_with_nothing_remembered_has_no_note(self):
        state = _state(**{
            TURN_LANGUAGE_KEY: "Ukrainian", REPLY_LANGUAGE_KEY: "Ukrainian", UI_LOCALE_KEY: "uk",
            "_turn_message": "напиши 1 пост про чай",
        })
        del state["_chat_output_language"]
        assert normalize_plan(state, PostPlan(brief="чай")).sticky_language is None

    def test_no_note_without_a_remembered_language(self):
        state = _state()
        del state["_chat_output_language"]
        norm = normalize_plan(state, PostPlan(brief="tea"))
        assert norm.languages == [None]
        assert norm.sticky_language is None

    def test_no_note_when_a_recreate_keeps_the_selected_posts_language(self):
        state = _state(
            posts=[{"id": "p1", "post": "An English post"}],
            selected_post_id="p1", _turn_message="redo this one",
        )
        norm = normalize_plan(state, PostPlan(brief="x", archive_first="selected"))
        assert norm.languages == [None]  # the writer reads the source post's language
        assert norm.sticky_language is None


def _finalize(summary, state):
    ctx = FakeCtx(state)
    event = asyncio.run(create_finalize_node(ctx, summary))
    return event.content.parts[0].text


class TestCreateFinalizeLine:
    LINE = 'Written in Spanish, the language you chose earlier — say "in English" to switch.'

    def test_the_reply_names_the_language_and_how_to_switch(self):
        msg = _finalize({"created": 1, "failed": 0, "sticky_language": "Spanish"},
                        {REPLY_LANGUAGE_KEY: "English"})
        assert msg == f"Created!\n\n{self.LINE}"

    def test_it_follows_the_other_notes(self):
        msg = _finalize(
            {"created": 1, "failed": 0, "notes": ["Other note."], "sticky_language": "Spanish"},
            {REPLY_LANGUAGE_KEY: "English"},
        )
        assert msg == f"Created!\n\nOther note.\n\n{self.LINE}"

    @pytest.mark.parametrize("summary", [
        {"created": 1, "failed": 0},
        {"created": 1, "failed": 0, "sticky_language": None},
        {"created": 0, "failed": 1, "failures": ["boom"], "sticky_language": "Spanish"},
    ])
    def test_no_line_without_the_field_or_without_a_post(self, summary):
        msg = _finalize(summary, {REPLY_LANGUAGE_KEY: "English"})
        assert "Written in" not in msg

    def test_a_ukrainian_reply_is_localized_whole(self, monkeypatch):
        # As many lines as the English: a translation that drops one is refused.
        UK = "Створено!\n\nНаписано іспанською — скажіть «українською», щоб змінити."
        llm = install_fake_openrouter(
            monkeypatch, FakeOpenRouterClient(lambda call: UK, repeat_last=True)
        )
        msg = _finalize({"created": 1, "failed": 0, "sticky_language": "Spanish"},
                        {REPLY_LANGUAGE_KEY: "Ukrainian"})
        assert msg == UK
        assert len(llm.calls) == 1
        assert 'say "in Ukrainian" to switch' in llm.calls[0].prompt


async def test_the_hand_off_tool_never_names_the_writer_to_the_user():
    result = await hand_off_to_writer("2 posts on tea", SimpleNamespace(state={}))
    message = result["message"]
    assert "first person" in message
    assert "takes over" not in message
