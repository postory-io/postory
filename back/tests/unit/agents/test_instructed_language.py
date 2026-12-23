"""A post language the creator's writing instructions name wins over the message's own language: hashtags in English,
under instructions asking for Hindi or Kannada captions, got an English caption."""

import pytest

from app.agents.graph.agent_v2.apply_tool import BATCH_KEY
from app.agents.graph.pipeline.briefs import build_brief
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.graph.reply_language import TURN_LANGUAGE_KEY
from app.agents.shared.constants import RUN_SCOPE_KEY

WINS = "One thing wins over this: when the Creator's Custom Instructions below name the language"
RULES = "Write captions in Hindi or Kannada."
BATCH = {"turn": "t", "actions": [{"kind": "create", "source": "topic", "brief": "A caption for video 1"}]}


def _state(instructions="", **extra):
    return {"mode": {"name": "Auto", "slug": "auto"}, "posts": [], BATCH_KEY: BATCH, RUN_SCOPE_KEY: "a1",
            "_turn_message": "#AIComedy #HindiComedy",
            "_agent_preferences": {"writer_preferences": {"enabled": True, "content": instructions}}, **extra}


def _brief(state, language=None, **plan):
    norm = normalize_plan(state, PostPlan(**{"brief": "A caption for video 1", "sub_mode": "CREATE", **plan}))
    return norm, build_brief(state, norm, 0, 1, language or norm.languages[0], "", "", "", "")


@pytest.mark.parametrize("turn_language", ["English", "Ukrainian", ""])
def test_instructions_win_over_the_messages_language(turn_language):
    norm, brief = _brief(_state(RULES, **{TURN_LANGUAGE_KEY: turn_language}))
    assert norm.languages == [None]
    assert WINS in brief and RULES in brief


def test_no_instructions_no_line_and_the_uk_ru_read_stands():
    norm, brief = _brief(_state(**{TURN_LANGUAGE_KEY: "Ukrainian"}))
    assert norm.languages == ["Ukrainian"] and WINS not in brief


def test_a_language_the_task_sets_and_the_users_own_text_stand():
    state = _state(RULES, **{TURN_LANGUAGE_KEY: "English"})
    assert WINS not in _brief(state, language="Spanish")[1]
    assert WINS not in _brief(state, sub_mode="FROM_TEXT", source_text="My own words, as I wrote them.")[1]
