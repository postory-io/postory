"""The model read the user right and code threw it away, or left a dead end.

Pinned here, no model called:

* the words naming which posts an edit or a save covers, paraphrased ("…" for
  "…"), keep those posts; posts still left out are named in the reply;
* an image or a text change asked with a save or schedule, its words from the request
  the last turn asked about, is made — once; one not made is said in one line;
* "save it" right after a turn that wrote or changed one post saves that post;
* "no post 9" lists the posts to pick from;
* a reply send the balance does not cover says how many it covers.
"""

from __future__ import annotations

from app.agents.graph.pipeline import edit_first, image_first
from app.agents.graph.pipeline.edit_planner_recovery import board_choices, position_not_found
from app.agents.graph.pipeline.edit_post_ids import dropped_note, posts_named, scope_to_named_post
from app.agents.graph.pipeline.last_created import LAST_ACTED_KEY, LAST_CREATED_KEY
from app.agents.graph.pipeline.manage import _default_save_target, _scope_manage
from app.agents.graph.pipeline.manage_schemas import ManageOperation
from app.agents.graph.pipeline.reply_send import covered_line, reply_line
from app.agents.graph.pipeline.schemas import EditOperation, EditPlan
from app.agents.graph.pipeline.unchanged_edit import unchanged_message
from app.agents.shared.turn_quotes import ASKED_REQUEST_KEY
from app.agents.graph.reply_language import unmark  # code's quote marks

BOARD = [{"id": "p1", "post": "Morning routines that stick, and why most of them fail by day three"},
         {"id": "p2", "post": "Three tools I use"}, {"id": "p3", "post": "A short thread on focus"}]


def _state(message: str, **extra) -> dict:
    return {"posts": [dict(p) for p in BOARD], "_turn_message": message, "selected_post_id": None, **extra}


def _plan(*ids, position=2, quote=""):
    return EditPlan(referenced_position=position, target_quote=quote,
                    operations=[EditOperation(post_id=i, op="polish", instruction="Shorter.") for i in ids])


# --- which posts ------------------------------------------------------------------------

def test_a_quote_with_the_users_words_in_order_keeps_every_post():
    state = _state("зроби пости 2 та 3 коротшими")
    assert posts_named(state, "пости 2 3") is None
    plan = scope_to_named_post(state, _plan("p2", "p3", quote="пости 2 3"))
    assert [op.post_id for op in plan.operations] == ["p2", "p3"]


def test_a_paraphrased_quote_keeps_the_posts_whose_numbers_the_user_wrote():
    state = _state("зроби пости 2 та 3 коротшими")
    assert posts_named(state, "2 і 3") == {"p2", "p3"}
    plan = scope_to_named_post(state, _plan("p2", "p3", "p1", quote="2 і 3"))
    assert [op.post_id for op in plan.operations] == ["p2", "p3"]  # post 1 was never named
    assert dropped_note(state) == "I changed only posts 2 and 3 — say so if you meant post 1 too."


def test_no_quote_still_edits_the_named_post_alone_and_says_so():
    state = _state("make post 2 shorter")
    plan = scope_to_named_post(state, _plan("p2", "p1"))
    assert [op.post_id for op in plan.operations] == ["p2"]
    assert dropped_note(state) == "I changed only post 2 — say so if you meant post 1 too."


def test_a_quote_naming_a_number_the_user_never_wrote_adds_no_post():
    state = _state("make post 2 shorter")
    assert posts_named(state, "posts 2 and 3") == {"p2"}


def test_a_save_with_a_selection_keeps_the_paraphrased_posts_an_archive_stays_exact():
    state = _state("збережи 2 та 3", selected_post_id="p2")
    saves = [ManageOperation(action="save_to_drafts", post_id=i) for i in ("p2", "p3")]
    assert [op.post_id for op in _scope_manage(state, saves, "2 і 3")] == ["p2", "p3"]
    archives = [ManageOperation(action="archive", post_id=i) for i in ("p2", "p3")]
    assert [op.post_id for op in _scope_manage(state, archives, "2 і 3")] == ["p2"]


# --- an image or a text change asked with a save ------------------------------------------

def _decision(field: str, quote: str) -> dict:
    flag = "image_requested" if field == "image_quote" else "edit_requested"
    return {"intent": "MANAGE", flag: True, field: quote}


def test_an_image_quoted_from_the_asked_request_is_drawn_once():
    state = _state("@my_x", **{ASKED_REQUEST_KEY: "add an image of a cat and save it"})
    assert image_first.start(state, "MANAGE", _decision("image_quote", "add an image of a cat")) is True
    # The next turn answering again from the same request never buys the image twice.
    state["_turn_message"] = "the second one"
    assert image_first.start(state, "MANAGE", _decision("image_quote", "add an image of a cat")) is False
    assert image_first.skipped_line(state).startswith("I didn't make an image this time")


def test_an_image_with_no_post_to_go_on_is_said():
    state = {**_state("add an image of a cat and save it"), "posts": []}
    assert image_first.start(state, "MANAGE", _decision("image_quote", "add an image of a cat")) is False
    assert image_first.skipped_line(state) == "I didn't make an image: there's no post in this chat to put it on."
    message, _ = image_first.with_image_text(state, "Saved to drafts!")
    assert message.endswith(image_first.skipped_line(state))


def test_a_text_change_quoted_from_the_asked_request_runs_first():
    state = _state("@my_x", **{ASKED_REQUEST_KEY: "make it shorter and save it"})
    assert edit_first.start(state, "MANAGE", _decision("edit_quote", "make it shorter")) == "EDIT"
    assert edit_first.skipped_line(state) == ""


def test_a_text_change_made_already_is_not_made_again_nor_said_undone():
    # The last turn made it — "I didn't change the text this time" would say it was not.
    state = _state("@my_x", **{ASKED_REQUEST_KEY: "make it shorter and save it",
                               edit_first.EDITED_FOR_KEY: ["make it shorter and save it"]})
    edit_first.start_turn(state)  # the last turn's edit is this turn's to know
    assert edit_first.start(state, "MANAGE", _decision("edit_quote", "make it shorter")) is None
    assert edit_first.skipped_line(state) == ""
    message, _ = image_first.with_image_text(state, "Saved to drafts!")
    assert message == "Saved to drafts!"


def test_a_text_change_in_no_text_of_the_user_is_said_not_made():
    state = _state("@my_x", **{ASKED_REQUEST_KEY: "make it shorter and save it"})
    assert edit_first.start(state, "MANAGE", _decision("edit_quote", "rewrite it as a poem")) is None
    assert edit_first.skipped_line(state).startswith("I didn't change the text this time")
    message, _ = image_first.with_image_text(state, "Saved to drafts!")
    assert message == f"Saved to drafts!\n\n{edit_first.skipped_line(state)}"


def test_a_new_turn_clears_the_skipped_lines():
    state = _state("x", **{edit_first.EDIT_SKIPPED_KEY: "unproven", image_first.IMAGE_SKIPPED_KEY: "no_post"})
    edit_first.start_turn(state)
    assert edit_first.skipped_line(state) == "" and image_first.skipped_line(state) == ""


# --- "save it" ---------------------------------------------------------------------------

def test_save_it_after_a_one_post_turn_saves_that_post():
    assert _default_save_target(_state("save it", **{LAST_CREATED_KEY: {"post_ids": ["p3"]}})) == "p3"
    assert _default_save_target(_state("save it", **{LAST_ACTED_KEY: ["p2"]})) == "p2"
    assert _default_save_target(_state("save it", selected_post_id="p1", **{LAST_ACTED_KEY: ["p2"]})) == "p1"
    assert _default_save_target(_state("save it", **{LAST_CREATED_KEY: {"post_ids": ["p1", "p2"]}})) == ""


# --- "no post 9" -------------------------------------------------------------------------

def test_no_post_nine_lists_the_posts_to_pick_from():
    answer = position_not_found(_state("edit post 9"), EditPlan(referenced_position=9))
    assert unmark(answer) == ("There's no post 9 — this chat has 3 posts. Which one did you mean?\n"
                      "1. “Morning routines that stick, and why most of them fail by…”\n"
                      "2. “Three tools I use”\n3. “A short thread on focus”")
    assert board_choices({"posts": [{"id": "p1"}]}) == ""


# --- unchanged edit ----------------------------------------------------------------------

def test_an_unchanged_edit_says_why_and_the_next_step():
    msg = unchanged_message({"unchanged": 1, "unchanged_positions": [2], "unchanged_change": "shorter hook"},
                            alone=True)
    assert msg.startswith("Post 2 already does what you asked (shorter hook), so I left it as it was.")
    assert "rephrase" not in msg and "try saying" not in msg


# --- reply send --------------------------------------------------------------------------

def test_a_send_the_balance_does_not_cover_says_how_many_it_covers():
    outcome = {"code": "refreshed", "reason": "credit_limit", "ticked": 10, "covers": 6}
    assert reply_line(outcome, uk=False) == (
        "Nothing was sent: your balance covers 6 of the 10 ticked replies. The card below now ticks 6 — "
        "press Send to send those 6 replies now, or buy credits for all 10.")
    assert covered_line({**outcome, "covers": 0}).startswith("Nothing was sent: your balance doesn't cover a single")
    assert covered_line({"code": "refreshed", "reason": "credit_limit"}) is None  # no numbers: the fixed line


# --- a calendar request the router sent to EDIT ------------------------------------------

def test_a_calendar_request_in_the_edit_branch_goes_on_to_schedule():
    import asyncio

    from app.agents.graph.finalize import edit_finalize_node
    from app.agents.graph.pipeline.edit_plan_resolution import TO_SCHEDULE_KEY, resolve_edit_plan
    from tests.support.fakes.graph import FakeCtx

    ctx = FakeCtx(_state("і на Threads"))
    plan = EditPlan(error="Це про планування, а не редагування тексту.", error_code="calendar_ask")
    assert asyncio.run(resolve_edit_plan(ctx, plan)) == (None, plan.error)
    assert ctx.state[TO_SCHEDULE_KEY] is True
    event = asyncio.run(edit_finalize_node(ctx, {"updated": 0, "created": 0, "failed": 0, "error": plan.error}))
    assert event.actions.route == "SCHEDULE" and ctx.state["_turn_intent"] == "SCHEDULE"
    assert not ctx.run_calls  # no re-plan, no writer


# --- a count or length quoted in another form of the user's words -------------------------

def test_a_count_quoted_with_an_inflected_word_is_this_turns():
    from app.agents.graph.pipeline.planner import char_limit_quoted, count_quoted

    state = {"_turn_message": "Напиши 3 коротких пости українською про каву"}
    assert count_quoted(state, 3, "3 короткі пости")  # the planner's «…» for «…»
    assert not count_quoted(state, 2, "2 короткі пости")  # a number never by its form
    # An earlier turn's count is still not this turn's.
    later = {"_turn_message": "Напиши пост про чай"}
    assert not count_quoted(later, 3, "3 короткі пости")
    assert char_limit_quoted({"_turn_message": "до 200 символів"}, 200, "до 200 символи")
