"""A quote one wrong edge word off the user's keeps the planner's destination.

Prod 11-28: "Write one short Threads post about … Don't schedule it." — the create planner declared
threads but quoted its prompt's example "a Threads post", the span check dropped it, and the card went
to the chat's main Instagram account. The declared platform now also stands when the quote, its first
or last word (or both) dropped, is a span of two or more of the user's words that still holds the
network's registry name or alias. A network carried from an earlier turn, or named this turn only as a
topic, is still dropped (qa round 1: "Make another one about Threads growth").
"""

import pytest

from app.agents.shared.turn_quotes import ASKED_REQUEST_KEY, holds_name
from app.agents.tools.post_limits import TURN_ALSO_KEY, set_turn_destination, validated_destination

MESSAGE = "Write one short Threads post about why small teams ship faster. Don't schedule it."


def _state(message=MESSAGE, **extra):
    return {"_turn_message": message, **extra}


def test_a_quote_one_edge_word_off_keeps_the_network():
    assert validated_destination(_state(), "threads", "a Threads post") == "threads"
    assert set_turn_destination(_state(), "threads", "a Threads post") == "threads"
    assert validated_destination(_state("post for X please, on pricing"), "x", "a post for X") == "x"
    assert validated_destination(_state("Write one short X post about pricing"), "x", "an X post") == "x"
    assert validated_destination(_state("write one Threads post today"), "threads", '"a Threads post now"') \
        == "threads"  # both edge words wrong, quote marks around it


def test_a_correct_quote_still_passes():
    assert validated_destination(_state(), "threads", "one short Threads post") == "threads"


def test_a_network_named_only_as_a_topic_is_dropped():
    # qa round 1: the planner carries Threads over and quotes an earlier turn's words.
    assert validated_destination(_state("Make another one about Threads growth"), "threads", "a Threads post") is None
    # "Threads post" is not a span of "Threads posts".
    assert validated_destination(_state("Tips for writing Threads posts"), "threads", "a Threads post") is None


def test_a_network_not_named_this_turn_is_still_dropped():
    assert validated_destination(_state("Make another one about onboarding"), "threads", "a Threads post") is None
    assert validated_destination(_state(), "bluesky", "for Bluesky") is None


def test_a_trimmed_span_that_lost_the_name_is_no_rescue():
    # "the post" is the user's, but it does not name Threads.
    assert validated_destination(_state("write the post about launch for Threads"), "threads", "the post Threads") \
        is None


def test_one_word_left_is_no_rescue():
    assert validated_destination(_state("Write it for Threads"), "threads", "on Threads") is None


@pytest.mark.parametrize("message", [
    "write a thread about X growth",
    "Write a thread about our launch",
    "make it a 5-part thread",
])
def test_the_thread_format_never_names_threads(message):
    assert validated_destination(_state(message), "threads", "a Threads post") is None


def test_x_inside_a_word_is_not_x():
    for message in ("Write a post about my new Xbox", "a post about x-ray safety", "explain the box model"):
        assert validated_destination(_state(message), "x", "a post for X") is None


def test_an_alias_the_user_typed_names_its_network():
    state = _state("Write a short tweet for twitter about our launch")
    assert validated_destination(state, "x", "for Twitter please") == "x"
    assert validated_destination(state, "twitter", "tweet for twitter today") == "x"


def test_the_brief_and_asked_request_open_as_for_the_quote():
    from app.agents.tools.handoff import HANDOFF_BRIEF_KEY

    state = _state("smoky fig and cedar, out Friday", **{ASKED_REQUEST_KEY: "Write one Threads post about our candle"})
    assert validated_destination(state, "threads", "a Threads post") == "threads"
    state = _state("go", **{HANDOFF_BRIEF_KEY: "One short post for Bluesky on the launch"})
    assert validated_destination(state, "bluesky", "a post for Bluesky") == "bluesky"


def test_also_destinations_under_the_same_quote():
    state = _state("Write one post for X and Threads about pricing")
    assert set_turn_destination(state, "x", "an X and Threads", ["threads", "bluesky"]) == "x"
    assert state[TURN_ALSO_KEY] == ["threads"]


def test_holds_name_reads_a_whole_name_case_and_spacing_ignored():
    assert holds_name("A THREADS post", "Threads")
    assert not holds_name("a thread post", "Threads")
    assert not holds_name("threadsy", "Threads")
    assert holds_name("X's limit", "X")
    assert holds_name("post on google  business profile", "Google Business Profile")
    assert not holds_name("google business", "Google Business Profile")
    assert not holds_name("anything", "")
