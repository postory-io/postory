"""The Recreate button with no post selected recreates the board as it is.

qa: a uk-UI user with 3 English posts pressed Recreate with nothing
selected; the turn's message was the button's label «…», the router read
it as Ukrainian, and the planner chose 1 post — 3 English posts became 1 Ukrainian
one. An en-UI user's Ukrainian post came back in English. The label is fixed UI
text: the board decides — one replacement per post, each written from
that post in its own language, a thread kept a thread.
"""

import pytest

from app.agents.graph.pipeline import dispatch
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.shared.constants import RECREATE_INTENT, TURN_INTENT_KEY
from tests.support.fakes.graph import FakeCtx

# The node module's autouse fixtures (offline batch guard, pinned writer model).
from tests.test_graph_dispatch_node import (  # noqa: F401
    _offline_batch_guard,
    _pinned_model_config,
    _run,
    _state,
    _summary,
)

EN_BOARD = [
    {"id": "p1", "post": "Coffee first, emails later."},
    {"id": "p2", "post": "Shipping beats polishing.", "requested_char_limit": 200},
    {"id": "p3", "post": "Hook one", "parts": ["Hook one", "Point two", "Close three"],
     "is_thread": True},
]
UK_BOARD = [{"id": "u1", "post": "Кава спершу, листи потім."}]

# What the planner and router made of the label on qa's run: a language and a count.
LABEL_PLAN = dict(
    brief="recreate", count=1, count_explicit=True, count_quote="Перестворити",
    output_language="Ukrainian", output_language_quote="Перестворити",
)


def _button_state(posts, label, locale, router_says, **extra):
    return _state(**{
        "posts": [dict(p) for p in posts], "_turn_message": label, "_ui_locale": locale,
        "_turn_reply_language": router_says, "social_connection_platform": "x",
        TURN_INTENT_KEY: RECREATE_INTENT, **extra,
    })


class TestTheBoardDecides:
    def test_uk_ui_english_board_gives_three_english_replacements(self):
        state = _button_state(EN_BOARD, "Перестворити", "uk", "Ukrainian")
        norm = normalize_plan(state, PostPlan(**LABEL_PLAN))

        assert norm.plan.archive_first == "all"
        assert norm.total_posts == 3
        items = norm.board_recreate
        # No language set: each writer writes in its source post's language.
        assert [item.languages for item in items] == [[None], [None], [None]]
        assert [item.recreate_source_text for item in items] == [
            "Coffee first, emails later.", "Shipping beats polishing.",
            "Hook one\n\nPoint two\n\nClose three",
        ]
        assert "_chat_output_language" not in state  # the label is never remembered

    def test_en_ui_ukrainian_board_stays_ukrainian(self):
        state = _button_state(UK_BOARD, "Recreate", "en", "English")
        norm = normalize_plan(state, PostPlan(brief="recreate", output_language="English",
                                              output_language_quote="Recreate"))
        assert norm.total_posts == 1
        assert norm.board_recreate[0].languages == [None]
        assert norm.board_recreate[0].recreate_source_text == "Кава спершу, листи потім."

    def test_an_earlier_chat_language_does_not_decide_either(self):
        state = _button_state(EN_BOARD, "Перестворити", "uk", "Ukrainian",
                              _chat_output_language="Ukrainian")
        norm = normalize_plan(state, PostPlan(brief="recreate"))
        assert all(item.languages == [None] for item in norm.board_recreate)

    def test_a_thread_stays_a_thread_and_each_post_keeps_its_length(self):
        state = _button_state(EN_BOARD, "Recreate", "en", "English")
        items = normalize_plan(state, PostPlan(brief="recreate")).board_recreate
        assert [item.is_thread for item in items] == [False, False, True]
        assert items[2].thread_parts == 3
        assert items[1].char_limit == 200

    def test_a_thread_on_a_platform_without_threads_becomes_one_post(self):
        state = _button_state(EN_BOARD, "Recreate", "en", "English",
                              social_connection_platform="linkedin")
        norm = normalize_plan(state, PostPlan(brief="recreate"))
        assert not any(item.is_thread for item in norm.board_recreate)
        assert norm.thread_refusal_note and norm.board_recreate[2].thread_refusal_note

    def test_one_configured_session_language_still_wins(self):
        state = _button_state(EN_BOARD, "Recreate", "en", "English",
                              language=[{"name": "Polish"}])
        items = normalize_plan(state, PostPlan(brief="recreate")).board_recreate
        assert [item.languages for item in items] == [["Polish"]] * 3


class TestOtherPathsUnchanged:
    def test_selected_card_recreate_follows_its_post(self):
        state = _button_state(EN_BOARD, "Перестворити", "uk", "Ukrainian", selected_post_id="p2")
        norm = normalize_plan(state, PostPlan(brief="recreate"))
        assert norm.plan.archive_first == "selected"
        assert norm.total_posts == 1 and not getattr(norm, "board_recreate", [])
        assert norm.languages == [None]
        assert norm.recreate_source_text == "Shipping beats polishing."
        assert norm.char_limit == 200

    def test_selected_card_ignores_a_language_quoted_from_the_label(self):
        state = _button_state(EN_BOARD, "Перестворити", "uk", "Ukrainian", selected_post_id="p2")
        norm = normalize_plan(state, PostPlan(**LABEL_PLAN))
        assert norm.total_posts == 1 and norm.languages == [None]
        assert norm.recreate_source_text == "Shipping beats polishing."
        assert "_chat_output_language" not in state

    def test_typed_rewrite_follows_the_typed_language(self):
        message = "rewrite them all in Ukrainian"
        state = _state(posts=[dict(p) for p in EN_BOARD], _turn_message=message,
                       _ui_locale="en", _turn_reply_language="English")
        norm = normalize_plan(state, PostPlan(
            brief="rewrite", archive_first="all",
            output_language="Ukrainian", output_language_quote="in Ukrainian",
        ))
        assert not getattr(norm, "board_recreate", [])
        assert norm.plan.archive_first == "all"  # a proposal: no button, no wipe
        assert norm.languages == ["Ukrainian"]


class TestDispatch:
    async def test_one_writer_per_board_post_each_briefed_with_its_own_post(self, monkeypatch):
        runs = []

        async def _record(_ctx, _slug, brief, norm, index, guard=None):
            runs.append((brief, norm))
            return {"success": True, "post_id": f"new{index}"}

        monkeypatch.setattr(dispatch, "run_one_post", _record)
        state = _button_state(EN_BOARD, "Перестворити", "uk", "Ukrainian")

        summary = _summary(await _run(FakeCtx(state), dict(LABEL_PLAN)))

        assert summary["created"] == 3
        assert state["posts"] == [] and state["_turn_archived_count"] == 3
        for (brief, norm), post in zip(runs, EN_BOARD):
            assert "Write in Ukrainian" not in brief
            assert "same language as the post being recreated" in brief
            assert post["post"] in brief
            assert "option 1 of" not in brief and "option 2 of" not in brief
        assert [norm.is_thread for _, norm in runs] == [False, False, True]
        assert "## Thread" in runs[2][0]


@pytest.mark.parametrize("router_says", ["Ukrainian", "Russian"])
def test_the_router_reading_the_label_never_sets_the_language(router_says):
    state = _button_state(EN_BOARD, "Перестворити", "uk", router_says)
    norm = normalize_plan(state, PostPlan(brief="recreate"))
    assert norm.total_posts == 3
    assert all(item.languages == [None] for item in norm.board_recreate)
