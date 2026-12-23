"""A schedule of a post named by its kind alone never takes an empty draft; a calendar post's preflight refusal
names the post, says why and gives a step the chat can take.

Prod 11-24: a new Home chat, nothing on the board, "schedule a post" — the planner picked the user's one undated
draft (no text, no media) by its kind, the preflight refused it with ``empty_part`` and the reply said only "open
it in the composer", which the chat cannot do. The plan and the results are the seams; no model, no database.
"""

from __future__ import annotations

from types import SimpleNamespace

from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY, SCHEDULE_LIST_KEY
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
from app.agents.graph.pipeline.schedule_targets import _calendar_block, unnamed_post
from app.agents.graph.pipeline.schedule_which_post import NOTHING_TO_SCHEDULE, choices, schedulable
from app.agents.graph.schedule_finalize import result_line
from app.agents.graph.schedule_refusals import _nothing_line, asks_user, planner_question
from app.agents.graph.reply_language import unmark  # code's quote marks

CID = "48c16bdb-0000-0000-0000-000000000001"
BLANK = {"kind": "draft", "undated": True, "post_id": "d0", "at": None, "made_at": "2026-11-16T08:00:00+00:00",
         "connection_ids": [CID], "preview": "", "blank": True}
COFFEE = {"kind": "draft", "undated": True, "post_id": "d1", "at": None, "made_at": "2026-11-20T08:00:00+00:00",
          "connection_ids": [CID], "preview": "Coffee rituals that keep a team awake"}
TEA = {"kind": "draft", "post_id": "d2", "at": "2026-11-27T10:00:00+00:00", "connection_ids": [CID],
       "preview": "If your green tea tastes bitter"}


def _state(*listing: dict, posts=()) -> dict:
    return {"_timezone": "UTC", "posts": list(posts), SCHEDULE_LIST_KEY: [dict(i) for i in listing],
            SCHEDULE_ACCOUNTS_KEY: {CID: "x"}}


def _plan(**fields) -> SchedulePlan:
    return SchedulePlan.model_validate(fields)


def _by_kind(action="schedule_next_slot", **op) -> SchedulePlan:
    return _plan(operations=[{"action": action, "list": "calendar", "position": 1, "named_by": "kind", **op}])


def test_only_an_empty_draft_says_nothing_to_schedule_and_offers_a_step():
    state = _state(BLANK)
    plan = schedulable(state, _by_kind())
    assert plan.operations == [] and plan.error_code == NOTHING_TO_SCHEDULE
    summary = {"error_code": plan.error_code, "error": plan.error, "candidates": [], "choices": []}
    assert not asks_user(summary) and planner_question(summary) == ""
    en = _nothing_line(summary, False)
    assert en.startswith("There's no post here to schedule yet.") and "topic and a time" in en
    assert "composer" not in en
    assert _nothing_line(summary, True).startswith("Тут ще немає поста")


def test_board_op_on_an_empty_board_with_only_an_empty_draft_is_the_same():
    # The planner left the post to code (list=board, no position): unnamed_post would take the one draft.
    plan = schedulable(_state(BLANK), _plan(operations=[{"action": "schedule", "named_by": "kind"}]))
    assert plan.error_code == NOTHING_TO_SCHEDULE


def test_one_real_draft_is_scheduled_whatever_the_planner_picked():
    plan = schedulable(_state(BLANK, COFFEE), _by_kind(position=1))
    (op,) = plan.operations
    assert (op.list, op.position, op.post_id) == ("calendar", 2, "")
    # The planner already on the real one: left as it was.
    assert schedulable(_state(BLANK, COFFEE), _by_kind(position=2)) is None


def test_two_real_drafts_ask_which_one():
    state = _state(COFFEE, BLANK, TEA)
    plan = schedulable(state, _by_kind(position=2))
    assert plan.operations == [] and plan.error_code == "needs_post"
    assert plan.calendar_candidates == [1, 3] and plan.needs_post_action == "schedule_next_slot"
    board, lines = choices(state, plan)
    assert board == [] and len(lines) == 2 and "Coffee" in lines[0] and "green tea" in lines[1]
    summary = {"error_code": "needs_post", "candidates": board, "choices": lines}
    assert asks_user(summary) and "Which one do you mean?" in _nothing_line(summary, False)


def test_other_namings_and_board_posts_keep_the_plan():
    state = _state(BLANK, COFFEE)
    assert schedulable(state, _by_kind(named_by="number")) is None  # "schedule post 1": preflight answers
    assert schedulable(state, _by_kind(ref_date="2026-11-27")) is None
    board = _state(BLANK, COFFEE, posts=[{"id": "p1", "post": "A board post"}])
    assert schedulable(board, _by_kind(position=2)) is None  # a real draft picked with a board post here
    assert schedulable(board, _plan(operations=[{"action": "schedule", "list": "board", "position": 1,
                                                 "named_by": "kind"}])) is None
    assert schedulable(state, _plan(operations=[{"action": "cancel", "list": "calendar", "position": 1,
                                                 "named_by": "kind"}])) is None


def test_an_empty_draft_picked_beside_a_board_post_asks_among_the_real_ones():
    board = _state(BLANK, COFFEE, posts=[{"id": "p1", "post": "A board post"}])
    plan = schedulable(board, _by_kind(position=1))
    assert plan.error_code == "needs_post" and plan.candidates == [1] and plan.calendar_candidates == [2]
    alone = schedulable(_state(BLANK, posts=[{"id": "p1", "post": "A board post"}]), _by_kind(position=1))
    (op,) = alone.operations
    assert (op.list, op.position) == ("board", 1)


def test_a_schedule_ask_drops_empty_drafts():
    asked = _plan(error_code="needs_post", needs_post_action="schedule", calendar_candidates=[1, 2, 3])
    plan = schedulable(_state(BLANK, COFFEE, TEA), asked)
    assert plan.calendar_candidates == [2, 3]
    only_blank = _plan(error_code="needs_post", needs_post_action="schedule", calendar_candidates=[1])
    assert schedulable(_state(BLANK), only_blank).error_code == NOTHING_TO_SCHEDULE
    assert schedulable(_state(COFFEE, TEA), asked.model_copy(update={"calendar_candidates": [1, 2]})) is None


def test_unnamed_post_never_takes_an_empty_draft():
    plan = _plan(operations=[{"action": "open"}])
    named = unnamed_post(_state(BLANK, COFFEE), plan)
    assert [(o.list, o.position) for o in named.operations] == [("calendar", 2)]


def test_calendar_marks_an_empty_draft():
    block = _calendar_block([dict(BLANK), dict(COFFEE)], {CID: "x @a"})
    assert "[1] UNSCHEDULED DRAFT EMPTY (no text, no media — nothing to schedule)" in block
    assert "[2] UNSCHEDULED DRAFT on" in block


def _refused(issues, post_id="d0", op="schedule_next_slot") -> dict:
    return {"op": op, "ok": False, "code": "preflight_failed", "issues": issues, "connection_ids": [CID],
            "post_id": post_id}


def test_calendar_preflight_names_the_post_and_says_no_text():
    state = _state(BLANK)
    en = result_line(state, _refused(["empty_part"]), False)
    assert en.startswith("Your draft from Nov 16 has no text, so there's nothing to schedule.")
    assert "Paste the post's text here" in en and "composer" not in en
    uk = result_line(state, _refused(["empty_part"]), True)
    assert uk.startswith("Ваша чернетка від 16 лист. не має тексту") and "редактор" not in uk
    dated = result_line(_state({**TEA, "preview": "", "blank": True}), _refused(["empty_part"], "d2"), False)
    assert dated.startswith("Your draft for Fri Nov 27, 10:00 has no text")


def test_calendar_preflight_other_issues_name_the_post_by_its_words():
    state = _state(COFFEE)
    long = result_line(state, _refused(["text_too_long"], "d1"), False)
    assert unmark(long).startswith("“Coffee rituals that keep a team awake” is too long for X, so I can't schedule it.")
    assert unmark(long).endswith("I can split it into parts there, every word kept, or shorten it. Which one?")
    part = result_line(state, _refused(["empty_part"], "d1", op="publish_now"), False)
    assert "has an empty part, so I can't publish it." in part
    # A reconnect still says reconnect.
    assert "reconnecting" in result_line(state, _refused(["reconnect_required"], "d1"), False)


def test_board_post_preflight_keeps_the_composer_line():
    r = {**_refused(["empty_part"]), "board_n": 1}
    assert result_line(_state(BLANK), r, False) == (
        "This post can't be scheduled as it is — open it in the composer to fix it.")


def test_blank_reads_every_part_and_any_file():
    from app.services.studio_plan import _blank

    def post(content="", segments=(), media=False, **kw):
        return SimpleNamespace(id="p", content=content, social_connection_id=None, per_connection_settings={},
                               segments=[SimpleNamespace(content=c, position=i) for i, c in enumerate(segments)], **kw)

    assert _blank(post(" \n"), set())
    assert not _blank(post("Hi"), set())
    assert not _blank(post("", segments=["part two"]), set())
    assert not _blank(post(""), {"p"})


def test_an_ask_over_no_candidates_takes_the_one_real_draft_beside_an_empty_one():
    # QA round 2: the planner asked "which post?" with no candidates; the one real draft is the post.
    asked = _plan(error_code="needs_post", needs_post_action="schedule")
    plan = schedulable(_state(BLANK, COFFEE), asked)
    (op,) = plan.operations
    assert (op.action, op.list, op.position, op.post_id, op.at_local) == ("schedule", "calendar", 2, "", "")
    assert plan.error_code == "" and plan.calendar_candidates == []
    # A blank-only ask with a real draft elsewhere takes the real one too.
    only_blank = asked.model_copy(update={"calendar_candidates": [1]})
    assert schedulable(_state(BLANK, COFFEE), only_blank).operations[0].position == 2
    # Several real drafts: "which one?" among them, the empty one dropped; none: nothing to schedule.
    many = schedulable(_state(COFFEE, BLANK, TEA), asked)
    assert many.operations == [] and many.calendar_candidates == [1, 3] and many.needs_post_action == "schedule"
    assert schedulable(_state(BLANK), asked).error_code == NOTHING_TO_SCHEDULE
    # A board post here keeps the planner's ask.
    assert schedulable(_state(BLANK, COFFEE, posts=[{"id": "p1", "post": "A board post"}]), asked) is None


def test_an_ask_over_one_real_draft_is_done_on_it():
    # The live walk: the planner asked with calendar_candidates=[the real draft] — "Pick one below." over one post.
    asked = _plan(error_code="needs_post", needs_post_action="schedule", calendar_candidates=[2])
    (op,) = schedulable(_state(BLANK, COFFEE), asked).operations
    assert (op.action, op.list, op.position) == ("schedule", "calendar", 2)
    # A board post here, or a scheduled line, keeps the ask.
    assert schedulable(_state(BLANK, COFFEE, posts=[{"id": "p1", "post": "A board post"}]), asked) is None
    sched = {"kind": "scheduled", "post_id": "s1", "at": "2026-11-27T10:00:00+00:00", "connection_ids": [CID]}
    assert schedulable(_state(BLANK, sched), asked) is None
