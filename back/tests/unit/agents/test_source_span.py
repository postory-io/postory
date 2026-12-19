"""11: the user's own text is taken from their message by the planner's
anchors (``source_start`` / ``source_end``), never copied out by the model — a pasted
article that repeats paragraphs made GPT-6 Luna copy it until its output cap.

No model is called.
"""

from __future__ import annotations

from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.graph.pipeline.source_span import fill_source_text, source_span

PARAGRAPH = ("Our bakery opens at seven. Every loaf is shaped by hand, proofed overnight and baked "
             "before sunrise, so the first customers get bread that is still warm.")
ARTICLE = "\n\n".join([PARAGRAPH] * 30 + ["That is why we never close on Sundays — come and see."])
MESSAGE = f"Turn this into 3 posts:\n\n{ARTICLE}"


def _plan(**fields) -> PostPlan:
    return PostPlan(sub_mode="FROM_TEXT", brief="", **fields)


def test_a_repeated_paragraph_article_is_taken_whole_by_its_two_anchors():
    span = source_span(MESSAGE, "Our bakery opens at seven. Every loaf", "never close on Sundays — come and see.")
    assert span == ARTICLE  # the first opening to the last ending, punctuation hugging both ends
    assert not span.startswith("Turn this")


def test_anchors_ignore_case_spacing_and_punctuation_between_words():
    text = "Notes:\n«Shipping beats   perfection», every time!\nThanks."
    assert source_span(text, "shipping beats perfection", "every time") == "«Shipping beats   perfection», every time!"


def test_missing_or_crossed_anchors_give_nothing():
    assert source_span(MESSAGE, "words that are not there", "come and see") is None
    assert source_span("a b c d", "c d", "a b") is None
    assert source_span(MESSAGE, "", "come and see") is None


def test_fill_source_text_slices_this_turns_message():
    plan = _plan(source_start="Our bakery opens at seven.", source_end="come and see")
    fill_source_text({"_turn_message": MESSAGE}, plan)
    assert plan.source_text == ARTICLE


def test_fill_source_text_reads_an_earlier_message_when_this_turn_has_none():
    plan = _plan(source_start="Shipping beats perfection", source_end="every time")
    fill_source_text({"_turn_message": "I meant that as a post"}, plan, ["Shipping beats perfection. Every time."])
    assert plan.source_text == "Shipping beats perfection. Every time."


def test_no_anchors_keep_the_planners_copy_and_unfound_ones_never_leave_it_empty():
    copied = _plan(source_text="Short note to post.")
    fill_source_text({"_turn_message": "Short note to post."}, copied)
    assert copied.source_text == "Short note to post."

    lost = _plan(source_start="nowhere to be found", source_end="also missing")
    fill_source_text({"_turn_message": MESSAGE}, lost)
    assert lost.source_text == MESSAGE

    kept = _plan(source_text="The planner's copy.", source_start="nowhere", source_end="missing")
    fill_source_text({"_turn_message": MESSAGE}, kept)
    assert kept.source_text == "The planner's copy."


def test_signs_an_anchor_carries_past_its_words_stay_in_the_span():
    """"Are you nuts?)" came back without its smiley — the span stopped at
    the first space after the last word, and every later recreate wrote from that copy."""
    text = "One tool can do it in a minute. Are you nuts? :)"
    assert source_span(text, "One tool can do it", "Are you nuts? :)") == text
    assert source_span(f"🔥 {text} 🚀 post it", "🔥 One tool can", "nuts? :) 🚀") == f"🔥 {text} 🚀"
    # Signs the anchor has and the text does not, or the text has and the anchor does not, add nothing.
    assert source_span("Ship it today. Post it", "Ship it", "today :)") == "Ship it today."
    assert source_span(text, "One tool can do it", "Are you nuts?") == "One tool can do it in a minute. Are you nuts?"
