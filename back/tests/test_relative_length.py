"""A length change with no number ("make post 1 a bit shorter") has a measured target.

Prod 11-26: a 292-character post came back 282 (-3%) while the reply said "shorter, about 15%" — the
planner's change_note, never measured. The planner sets ``EditOperation.relative_length``; code sizes
the target from the post (``edit_length.relative_target``) under the hard cap, feeds a miss back once
(``relative_band``) and the reply states the real lengths. The writer loop's side is in
``test_graph_edit_loop.TestRelativeLength``.
"""

import asyncio

import pytest

from app.agents.graph.pipeline.edit_length import (
    in_band, relative_band, relative_direction, relative_target, relative_words, target_miss,
)
from app.agents.graph.pipeline.edit_plan_resolution import resolve_edit_plan
from app.agents.graph.pipeline.schemas import EditOperation
from tests.support.fakes.graph import FakeCtx


@pytest.mark.parametrize("relative, source, cap, target", [
    ("a_bit_shorter", 292, None, 248),
    ("shorter", 292, None, 196),
    ("much_shorter", 292, None, 146),
    ("a_bit_longer", 150, None, 172),
    ("longer", 150, None, 225),
    ("much_longer", 150, None, 300),
    ("much_longer", 150, 280, 280),        # never above the hard cap
    ("longer", 290, 300, None),            # the cap leaves no room to grow: no target
    ("a_bit_shorter", 600, 500, 500),      # a post over its cap aims under it
    ("", 292, None, None),
    ("shorter", 0, None, None),
])
def test_the_target_is_sized_from_the_post_under_the_cap(relative, source, cap, target):
    assert relative_target(source, relative, cap) == target


def test_a_bit_shorter_that_cut_three_percent_is_a_miss():
    # The prod case: inside 248's ±25% band (186-310), but nowhere near "a bit shorter".
    band = relative_band(292, 248)
    assert band == (226, 270)
    assert in_band(282, 248) and not in_band(282, 248, band)
    miss = target_miss(282, 292, 248, None, asked="a bit shorter", band=band)
    assert miss and "asked for it a bit shorter, about 248 characters (between ~226 and ~270)" in miss
    assert target_miss(250, 292, 248, None, asked="a bit shorter", band=band) is None


def test_much_shorter_keeps_the_targets_own_band():
    assert relative_band(292, 146) == (110, 183)


def test_the_field_reads_only_its_values():
    op = EditOperation(post_id="p", op="rewrite", instruction="x", relative_length="SHORTER-ish")
    assert op.relative_length == ""
    assert EditOperation(post_id="p", op="rewrite", instruction="x",
                         relative_length="much_longer").relative_length == "much_longer"


def _resolved(message, **fields):
    state = {"posts": [{"id": "p1", "post": "y" * 292}], "_turn_message": message, "selected_post_id": None}
    op = {"post_id": "p1", "op": "rewrite", "instruction": "Make this post a bit shorter",
          "relative_length": "a_bit_shorter", "relative_length_quote": "a bit shorter"}
    plan, answer = asyncio.run(resolve_edit_plan(FakeCtx(state=state), {"operations": [op], **fields}))
    assert answer is None
    return plan


def test_a_relative_ask_of_this_turn_holds():
    assert _resolved("make post 1 a bit shorter").operations[0].relative_length == "a_bit_shorter"


def test_a_relative_ask_not_in_this_turns_message_is_dropped():
    assert _resolved("add an emoji").operations[0].relative_length == ""


def test_a_named_number_wins_over_a_relative_ask():
    plan = _resolved("make it a bit shorter, under 200 characters", user_char_limit=200,
                     char_limit_quote="under 200 characters", char_limit_is_max=True,
                     length_counts="post_characters")
    assert plan.user_char_limit == 200 and plan.operations[0].relative_length == ""


def test_the_reply_says_the_measured_lengths_not_the_planners_note():
    from app.agents.graph.pipeline.turn_headline import edit_done, edit_headline

    state = {"posts": [{"id": "a", "post": "a", "parts": None}]}
    op = EditOperation(post_id="a", op="rewrite", instruction="Make this post a bit shorter",
                       change_note="shorter, about 15%", relative_length="a_bit_shorter")
    result = [{"success": True, "kind": "updated", "post_id": "a", "lengths": [292, 249]}]
    assert edit_headline(state, edit_done(state, [op], result)) == "Updated post 1: now 249 characters (was 292)."


# Round 1: "make it 20% shorter" had no slot — relative_length "", change_note "20% shorter",
# no target, 243 -> 224 (-8%) and the reply said "20% shorter".

@pytest.mark.parametrize("percent, source, cap, target", [
    (-20, 243, None, 194),
    (30, 200, None, 260),
    (30, 200, 240, 240),       # never above the hard cap
    (-50, 300, None, 150),
    (3, 200, None, None),      # inside 5%: the instruction alone asks it
])
def test_a_percent_is_sized_from_the_post(percent, source, cap, target):
    assert relative_target(source, "", cap, percent) == target


def test_a_percent_wins_over_the_words_and_is_said_as_the_user_said_it():
    assert relative_target(200, "a_bit_shorter", None, -40) == 120
    assert relative_words("", -20) == "20% shorter" and relative_words("", 30) == "30% longer"
    assert relative_direction("", -20) == "shorter" and relative_direction("much_longer") == "longer"


def test_the_243_character_case_cut_eight_percent_is_a_miss():
    band = relative_band(243, 194)
    assert band == (170, 218)
    assert target_miss(224, 243, 194, None, asked="20% shorter", band=band)


@pytest.mark.parametrize("raw, value", [(-20, -20), ("30", 30), ("20%", 0), (None, 0), (-100, 0), (900, 0)])
def test_the_percent_field_reads_only_a_number_in_range(raw, value):
    assert EditOperation(post_id="p", op="rewrite", instruction="x", relative_percent=raw).relative_percent == value


def _resolved_percent(message, percent, quote, **fields):
    state = {"posts": [{"id": "p1", "post": "y" * 243}], "_turn_message": message, "selected_post_id": None}
    op = {"post_id": "p1", "op": "rewrite", "instruction": "Make this post shorter",
          "relative_percent": percent, "relative_length": "shorter", "relative_length_quote": quote}
    plan, answer = asyncio.run(resolve_edit_plan(FakeCtx(state=state), {"operations": [op], **fields}))
    assert answer is None
    return plan.operations[0]


def test_a_percent_of_this_turn_holds_and_drops_the_words():
    op = _resolved_percent("make it 20% shorter", -20, "20% shorter")
    assert op.relative_percent == -20 and op.relative_length == ""


@pytest.mark.parametrize("message, percent, quote", [
    ("add an emoji", -20, "20% shorter"),           # not this turn's
    ("make it 20% shorter", -30, "20% shorter"),    # its number is not in the quote
])
def test_a_percent_not_backed_by_its_quote_is_dropped(message, percent, quote):
    op = _resolved_percent(message, percent, quote)
    assert op.relative_percent == 0 and op.relative_length == ""
    assert op.dropped_length_ask == "shorter"  # still a length change: the reply is measured lengths


# QA FIX 2: "make it twenty percent longer" (+20, no digits in the quote) and "cut it to 80% of
# its length" (-20, the quote holds 80) both lost their target, and the first said change_note's
# "20% longer" on a post that went 165 -> 225.

@pytest.mark.parametrize("message, percent, quote", [
    ("make it twenty percent longer", 20, "twenty percent longer"),    # words: the span alone
    ("cut it to 80% of its length", -20, "to 80% of its length"),      # the complement form
    ("make it 130% of its length", 30, "130% of its length"),
])
def test_a_percent_in_words_or_as_its_complement_holds(message, percent, quote):
    op = _resolved_percent(message, percent, quote)
    assert op.relative_percent == percent and op.dropped_length_ask == ""


def test_the_log_says_what_failed(caplog):
    import logging

    with caplog.at_level(logging.INFO):
        _resolved_percent("add an emoji", -20, "20% shorter")
        _resolved_percent("make it 20% shorter", -30, "20% shorter")
    lines = [r.getMessage() for r in caplog.records if "relative length" in r.getMessage()]
    assert "is not a span of this turn's message" in lines[0]
    assert "holds another number" in lines[1]


def test_a_dropped_target_is_still_said_as_measured_lengths_never_the_note():
    from app.agents.graph.pipeline.turn_headline import edit_done, edit_headline

    op = _resolved_percent("make it 20% longer", 30, "20% longer")
    op = op.model_copy(update={"change_note": "20% longer"})
    state = {"posts": [{"id": "p1", "post": "a", "parts": None}]}
    result = [{"success": True, "kind": "updated", "post_id": "p1", "lengths": [165, 225], "length_ask": "longer"}]
    assert edit_headline(state, edit_done(state, [op], result)) == "Updated post 1: now 225 characters (was 165)."


@pytest.mark.parametrize("result, said", [
    # Measured: the lengths, never the note.
    ({"lengths": [243, 196], "length_ask": "shorter"}, "Updated post 1: now 196 characters (was 243)."),
    # A length ask with nothing measured (a thread): code's direction, no number from the note.
    ({"length_ask": "shorter"}, "Updated post 1: shorter."),
    ({"length_ask": "shorter", "network": "x"}, "Updated post 1: shorter X version."),
])
def test_a_length_asks_reply_never_takes_the_planners_note(result, said):
    from app.agents.graph.pipeline.turn_headline import edit_done, edit_headline

    state = {"posts": [{"id": "a", "post": "a", "parts": None}]}
    op = EditOperation(post_id="a", op="rewrite", instruction="Make this post shorter",
                       change_note="20% shorter", relative_percent=-20)
    done = edit_done(state, [op], [{"success": True, "kind": "updated", "post_id": "a", **result}])
    assert edit_headline(state, done) == said
