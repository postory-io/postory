"""A Recreate writes in the post's own stored language, into the post's own slot.

qa (b3): a uk-UI user recreated selected English card 2; with no language
passed, the writer was told "the same language as the selected post" and came back
Ukrainian in 1 of 2 runs, and the replacement moved to the end of the board.
Each post now records the language it was written in (the
plan's, else the writer's own reading — never a word list); a Recreate
asks for it outright, and the replacement takes the replaced card's place.
"""

import pytest

from app.agents.graph.pipeline import dispatch
from app.agents.graph.pipeline.briefs import build_brief
from app.agents.graph.pipeline.dispatch import run_one_post
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.graph.pipeline.writers import parse_writer_output
from app.agents.shared.constants import RECREATE_INTENT, TURN_INTENT_KEY
from app.agents.tools.post_language import language_stamp, post_language
from app.agents.tools.post_order import place_pending_posts
from app.services.sessions.state import get_posts_from_state
from tests.support.fakes.graph import FakeCtx

# The node module's autouse fixtures (offline batch guard, pinned writer model).
from tests.test_graph_dispatch_node import (  # noqa: F401
    _offline_batch_guard,
    _pinned_model_config,
    _run,
    _state,
    _summary,
)

T = "2026-10-30T00:00:00+00:00"


def _post(pid, text, language=None, **extra):
    return {"id": pid, "post": text, "created_at": T, "updated_at": T,
            **language_stamp(text, language, extra.get("parts")), **extra}


EN_BOARD = [
    _post("p1", "Coffee first, emails later.", "English"),
    _post("p2", "Shipping beats polishing.", "English"),
    _post("p3", "Small teams ship faster than big ones.", "English"),
]
MIXED_BOARD = [*EN_BOARD[:2], _post("u1", "Кава спершу, листи потім.", "Ukrainian")]


def _uk_state(posts, message="Перестворити", button=True, **extra):
    """A uk-UI session that once asked for Ukrainian in chat, the router reading uk."""
    return _state(**{
        "posts": [dict(p) for p in posts], "_turn_message": message, "_ui_locale": "uk",
        "_turn_reply_language": "Ukrainian", "_chat_output_language": "Ukrainian",
        "social_connection_platform": "x",
        **({TURN_INTENT_KEY: RECREATE_INTENT} if button else {}), **extra,
    })


class TestSelectedRecreateLanguage:
    def test_english_post_on_uk_ui_and_uk_chat_is_written_in_english(self):
        state = _uk_state(EN_BOARD, selected_post_id="p2")
        norm = normalize_plan(state, PostPlan(brief="recreate"))

        assert norm.plan.archive_first == "selected"
        assert norm.languages == ["English"]
        assert norm.recreate_source_text == "Shipping beats polishing."
        brief = build_brief(state, norm, 0, 1, norm.languages[0], "", "", "", "")
        assert "Write in English" in brief
        assert "Shipping beats polishing." in brief

    def test_a_post_with_no_stored_language_keeps_the_source_post_brief(self):
        state = _uk_state([_post("p2", "Shipping beats polishing.")], selected_post_id="p2")
        norm = normalize_plan(state, PostPlan(brief="recreate"))

        assert norm.languages == [None]
        brief = build_brief(state, norm, 0, 1, None, "", "", "", "")
        assert "same language as the post being recreated" in brief

    def test_an_edited_post_no_longer_claims_its_old_language(self):
        edited = {**EN_BOARD[1], "post": "Відвантаження краще за полірування."}
        assert post_language(edited) is None
        state = _uk_state([edited], selected_post_id="p2")
        assert normalize_plan(state, PostPlan(brief="recreate")).languages == [None]

    def test_a_typed_recreate_in_ukrainian_is_ukrainian(self):
        message = "recreate it in Ukrainian"
        state = _uk_state(EN_BOARD, message=message, button=False, selected_post_id="p2")
        norm = normalize_plan(state, PostPlan(
            brief="recreate", archive_first="selected",
            output_language="Ukrainian", output_language_quote="in Ukrainian",
        ))
        assert norm.languages == ["Ukrainian"]

    def test_one_configured_session_language_still_wins(self):
        state = _uk_state(EN_BOARD, selected_post_id="p2", language=[{"name": "Polish"}])
        assert normalize_plan(state, PostPlan(brief="recreate")).languages == ["Polish"]


class TestBoardRecreateLanguage:
    def test_mixed_board_passes_each_posts_language(self):
        state = _uk_state(MIXED_BOARD)
        norm = normalize_plan(state, PostPlan(brief="recreate"))
        assert [item.languages for item in norm.board_recreate] == [
            ["English"], ["English"], ["Ukrainian"],
        ]

    async def test_mixed_board_writers_are_told_en_en_uk(self, monkeypatch):
        briefs = []

        async def _record(_ctx, _slug, brief, _norm, index, _guard=None):
            briefs.append(brief)
            return {"success": True, "post_id": f"new{index}"}

        monkeypatch.setattr(dispatch, "run_one_post", _record)
        state = _uk_state(MIXED_BOARD)
        assert _summary(await _run(FakeCtx(state), {"brief": "recreate"}))["created"] == 3
        assert ["Write in English" in b for b in briefs] == [True, True, False]
        assert "Write in Ukrainian" in briefs[2]


class TestTheLanguageIsStoredAtCreation:
    def test_the_writer_reports_the_language_it_wrote(self):
        out = parse_writer_output('{"text": "Hi there", "parts": null, "language": "English"}')
        assert out.text == "Hi there" and out.language == "English"
        assert parse_writer_output('{"text": "Hi there", "parts": null}').language is None
        assert parse_writer_output({"text": "Hi", "language": 7}).language is None

    async def test_a_post_records_the_asked_language_else_the_writers_reading(self):
        state = _state(_turn_message="write a post about tea")
        norm = normalize_plan(state, PostPlan(brief="tea"))
        assert norm.languages == [None]
        ctx = FakeCtx(state, responses=['{"text": "Tea beats coffee.", "parts": null, "language": "English"}'])
        await run_one_post(ctx, "slug", "BRIEF", norm, 0)
        asked = norm.model_copy(update={"languages": ["Ukrainian"]})
        ctx2 = FakeCtx(state, responses=['{"text": "Чай кращий.", "parts": null, "language": "English"}'])
        await run_one_post(ctx2, "slug", "BRIEF", asked, 1)

        pending = sorted((v for k, v in state.items() if k.startswith("_pending_post:")),
                         key=lambda p: p["planned_ordinal"])
        assert [post_language(p) for p in pending] == ["English", "Ukrainian"]


class TestTheReplacementKeepsItsSlot:
    async def test_selected_recreate_lands_in_the_replaced_cards_place(self):
        state = _uk_state(EN_BOARD, selected_post_id="p2")
        ctx = FakeCtx(state, responses=[
            '{"text": "Done beats perfect, every time.", "parts": null, "language": "English"}',
        ])
        assert _summary(await _run(ctx, {"brief": "recreate"}))["created"] == 1

        pending = [v for k, v in state.items() if k.startswith("_pending_post:")]
        board = place_pending_posts(state["posts"], pending)
        assert [p["post"] for p in board] == [
            "Coffee first, emails later.", "Done beats perfect, every time.",
            "Small teams ship faster than big ones.",
        ]
        assert "slot_index" not in board[1] and "slot_before_id" not in board[1]
        assert post_language(board[1]) == "English"
        # The live view during the run shows it there too.
        active, _, _ = get_posts_from_state(state)
        assert [p.post for p in active] == [p["post"] for p in board]

    def test_last_card_and_several_replacements_keep_order(self):
        board = [{"id": "a"}, {"id": "b"}]
        pending = [
            {"id": "n2", "planned_ordinal": 1, "slot_before_id": None, "slot_index": 2},
            {"id": "n1", "planned_ordinal": 0, "slot_before_id": None, "slot_index": 2},
            {"id": "x"},
        ]
        assert [p["id"] for p in place_pending_posts(board, pending)] == ["a", "b", "n1", "n2", "x"]
        middle = [{**p, "slot_before_id": "b", "slot_index": 1} for p in pending[:2]]
        assert [p["id"] for p in place_pending_posts(board, middle)] == ["a", "n1", "n2", "b"]

    def test_a_post_with_no_slot_is_appended_as_before(self):
        board = [{"id": "a"}]
        assert [p["id"] for p in place_pending_posts(board, [{"id": "n"}])] == ["a", "n"]


# --- Round 2 -------------------------------------------------

THREAD = ["Hook: async beats meetings.", "Point: writing forces clarity.",
          "Proof: our standups went from 30 to 5 minutes.", "Close: try one async week."]
TOPIC_BOARD = [
    _post("t1", "My commute is my podcast hour.", "English"),
    _post("t2", "End the workday with a written shutdown list.", "English"),
    _post("t3", "A 30-minute call can almost always be an email.", "English"),
    _post("t4", THREAD[0], "English", parts=list(THREAD), is_thread=True),
    _post("t5", "Coffee breaks are where the real ideas show up.", "English"),
]


def _x_state(posts, **extra):
    """An en-UI, X-connected session whose last create turn was about coffee breaks."""
    return _state(**{
        "posts": [dict(p) for p in posts], "_turn_message": "Recreate", "_ui_locale": "en",
        "social_connection_platform": "x", TURN_INTENT_KEY: RECREATE_INTENT, **extra,
    })


COFFEE_BRIEF = "Write 1 short post about coffee breaks"


class TestARecreateRewritesItsOwnPost:
    async def test_board_writers_each_recreate_their_own_post_not_the_turn_brief(self, monkeypatch):
        briefs = []

        async def _record(_ctx, _slug, brief, _norm, index, _guard=None):
            briefs.append(brief)
            return {"success": True, "post_id": f"new{index}"}

        monkeypatch.setattr(dispatch, "run_one_post", _record)
        state = _x_state(TOPIC_BOARD)
        assert _summary(await _run(FakeCtx(state), {"brief": COFFEE_BRIEF}))["created"] == 5
        for brief, post in zip(briefs, TOPIC_BOARD):
            task = brief.split("\n\n## ")[0]
            assert COFFEE_BRIEF not in brief
            assert "Recreate the post in \"Post being recreated\"" in task
            assert "keep its topic and its point" in task
            assert post["post"] in brief

    def test_selected_button_recreate_ignores_the_turn_brief(self):
        state = _x_state(TOPIC_BOARD, selected_post_id="t3")
        norm = normalize_plan(state, PostPlan(brief=COFFEE_BRIEF))
        brief = build_brief(state, norm, 0, 1, norm.languages[0], "", "", "", "")
        assert COFFEE_BRIEF not in brief and "30-minute call" in brief

    def test_a_typed_recreate_keeps_what_the_user_asked_to_change(self):
        state = _x_state(TOPIC_BOARD, selected_post_id="t3", _turn_message="a funnier take on it")
        state.pop(TURN_INTENT_KEY)
        norm = normalize_plan(state, PostPlan(brief="a funnier take", archive_first="selected"))
        brief = build_brief(state, norm, 0, 1, norm.languages[0], "", "", "", "")
        assert "Recreate the post in" in brief
        # Code's task and the message as data, never the planner's brief.
        assert "What the user asked to change in it this turn: what their message below asks" in brief
        assert "<user_message>\na funnier take on it\n</user_message>" in brief


    def test_the_menu_recreate_keeps_the_posts_tone(self):
        # the card's Recreate turned the user's jab at their
        # readers into a softer question: the planner's brief never reaches this path.
        state = _x_state(TOPIC_BOARD, selected_post_id="t3")
        norm = normalize_plan(state, PostPlan(brief=COFFEE_BRIEF))
        task = build_brief(state, norm, 0, 1, norm.languages[0], "", "", "", "").split("\n\n## ")[0]
        assert "Recreate the post in" in task
        assert ("Keep its tone: a jab, slang or teasing question to its readers may be reworded, "
                "never softened or dropped.") in task


class TestASelectedThreadComesBackAThread:
    def test_a_four_part_thread_is_recreated_as_four_parts_from_all_four(self):
        state = _x_state(TOPIC_BOARD, selected_post_id="t4")
        # The planner read the label as a single post (qa: thread=False/None).
        norm = normalize_plan(state, PostPlan(brief=COFFEE_BRIEF, is_thread=False))
        assert (norm.is_thread, norm.thread_parts, norm.total_posts) == (True, 4, 1)
        assert norm.recreate_source_text == "\n\n".join(THREAD)
        brief = build_brief(state, norm, 0, 1, norm.languages[0], "", "", "", "")
        assert "EXACTLY 4 parts" in brief
        assert all(part in brief for part in THREAD)

    def test_the_button_never_turns_a_single_post_into_a_thread(self):
        state = _x_state(TOPIC_BOARD, selected_post_id="t3")
        norm = normalize_plan(state, PostPlan(brief="x", is_thread=True, thread_parts=5))
        assert (norm.is_thread, norm.thread_parts) == (False, None)


class TestTheStampCoversEveryPart:
    def test_editing_part_three_of_a_stamped_thread_makes_its_language_unknown(self):
        thread = TOPIC_BOARD[3]
        assert post_language(thread) == "English"
        edited = {**thread, "parts": [*THREAD[:2], "Доказ: стендапи скоротилися.", THREAD[3]]}
        assert edited["post"] == thread["post"]
        assert post_language(edited) is None

    def test_a_single_post_stamp_is_unchanged(self):
        assert post_language(_post("s", "One post.", "English", parts=None)) == "English"


# --- Round 3 -------------------------------------------------

import json  # noqa: E402

from app.agents.graph.pipeline.post_runs import BatchGuard  # noqa: E402

# The planner's one claim per post, from its own reading of the chat: one slot off
# the board and led by the last create turn's topic (board run 1).
DRIFTED_ANGLES = ["coffee breaks spark ideas", "podcasts turn travel into study",
                  "closing rituals end the day", "meetings that ought to be memos",
                  "async weeks win"]


def _recorder(monkeypatch):
    calls = []

    async def _record(_ctx, _slug, brief, norm, index, guard=None):
        calls.append({"brief": brief, "norm": norm, "guard": guard})
        return {"success": True, "post_id": f"new{index}"}

    monkeypatch.setattr(dispatch, "run_one_post", _record)
    return calls


def _thread_json(parts):
    return json.dumps({"text": parts[0], "parts": parts, "language": "English"})


class TestARecreateTakesNoPlannerClaim:
    async def test_board_writers_get_no_idea_of_the_planners(self, monkeypatch):
        calls = _recorder(monkeypatch)
        state = _x_state(TOPIC_BOARD)
        plan = {"brief": COFFEE_BRIEF, "angles": DRIFTED_ANGLES}
        assert _summary(await _run(FakeCtx(state), plan))["created"] == 5
        for call, post in zip(calls, TOPIC_BOARD):
            assert "This post's idea" not in call["brief"]
            assert not any(angle in call["brief"] for angle in DRIFTED_ANGLES)
            assert post["post"] in call["brief"]

    async def test_a_selected_recreate_gets_no_idea(self, monkeypatch):
        calls = _recorder(monkeypatch)
        state = _x_state(TOPIC_BOARD, selected_post_id="t3")
        plan = {"brief": COFFEE_BRIEF, "angles": DRIFTED_ANGLES[:1]}
        assert _summary(await _run(FakeCtx(state), plan))["created"] == 1
        assert "This post's idea" not in calls[0]["brief"] and DRIFTED_ANGLES[0] not in calls[0]["brief"]

    async def test_a_new_batch_still_gets_the_planners_ideas(self, monkeypatch):
        calls = _recorder(monkeypatch)
        state = _state(_turn_message="write 2 posts about focus")
        plan = {"brief": "focus", "count": 2, "count_explicit": True,
                "angles": ["deep work needs boredom", "meetings cost a day"]}
        assert _summary(await _run(FakeCtx(state), plan))["created"] == 2
        assert "## This post's idea\ndeep work needs boredom\n" in calls[0]["brief"]
        assert "## This post's idea\nmeetings cost a day\n" in calls[1]["brief"]


class TestASelectedThreadRecreateIsRewritten:
    async def test_the_thread_writer_gets_a_guard_and_every_part_to_rewrite(self, monkeypatch):
        calls = _recorder(monkeypatch)
        state = _x_state(TOPIC_BOARD, selected_post_id="t4")
        assert _summary(await _run(FakeCtx(state), {"brief": "Recreate"}))["created"] == 1
        (call,) = calls
        assert call["norm"].is_thread and call["norm"].thread_parts == 4
        assert "rewrite EVERY part" in call["brief"]
        assert isinstance(call["guard"], BatchGuard)
        # Measured against the whole thread, every part, not part 1 alone.
        assert call["guard"].is_replaced("\n\n".join(THREAD))

    async def test_a_new_thread_replacing_nothing_is_unchanged(self, monkeypatch):
        calls = _recorder(monkeypatch)
        state = _state(_turn_message="write a 3-part thread about focus")
        plan = {"brief": "focus", "is_thread": True, "thread_parts": 3}
        assert _summary(await _run(FakeCtx(state), plan))["created"] == 1
        assert calls[0]["guard"] is None
        assert "This post's idea" not in calls[0]["brief"]

    async def test_a_thread_reprinted_behind_a_new_part_one_is_rerolled(self):
        state = _x_state(TOPIC_BOARD, selected_post_id="t4")
        reprint = ["Meetings are where focus goes to die.", *THREAD[1:]]
        fresh = ["Our calendar was the problem, not our people.",
                 "Typing it out made every vague plan visible.",
                 "Five minutes of notes replaced half an hour of talk.",
                 "Give it one week and count the hours you get back."]
        ctx = FakeCtx(state, responses=[_thread_json(reprint), _thread_json(fresh)])
        assert _summary(await _run(ctx, {"brief": "Recreate"}))["created"] == 1

        assert len(ctx.run_calls) == 2
        retry = str(ctx.run_calls[1])
        assert "reads as a reprint of a version of it" in retry
        (pending,) = [v for k, v in state.items() if k.startswith("_pending_post:")]
        assert pending["parts"] == fresh


class TestTheRecreateButtonNeedsNoTopic:
    @pytest.mark.parametrize("selected", [None, "t3"])
    async def test_a_topic_less_plan_still_recreates_for_a_user_with_no_profile(self, monkeypatch, selected):
        calls = _recorder(monkeypatch)
        state = _x_state(TOPIC_BOARD, selected_post_id=selected)
        plan = {"brief": "Recreate", "needs_topic": True, "topic_from_profile": True}
        summary = _summary(await _run(FakeCtx(state), plan))
        assert not summary.get("needs_topic")
        assert summary["created"] == (5 if selected is None else 1)
        assert not any("comes from your profile" in note for note in summary["notes"])
        assert len(calls) == summary["created"]

    async def test_a_typed_command_with_no_topic_still_asks(self):
        state = _state(_turn_message="write a post")
        summary = _summary(await _run(FakeCtx(state), {"brief": "x", "needs_topic": True}))
        assert summary.get("needs_topic") is True
