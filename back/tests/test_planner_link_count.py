"""'Make a post from this video <link>' is one post, also after earlier turns.

In a chat whose earlier turns asked for other counts, the planner (Haiku 5.5) returned
count=1 with count_explicit=false and no count_quote, and the turn made (and charged) the
default three posts. The quote now comes before the count in the schema and the prompt
says a link turn's "a post" is count=1; normalize_plan logs the planner's raw count fields.
These tests script the planner's decision (fakes only): the model's reading itself is
proven by hand on the real model.
"""

import logging

import pytest

from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.planner import DEFAULT_COUNT
from app.agents.graph.pipeline.planner_prompt import _PLANNER_INSTRUCTION
from app.agents.graph.pipeline.schemas import PostPlan

URL = "https://www.youtube.com/watch?v=UF8uR6Z6KLc"
EARLIER = "User: write 2 short posts about morning walks\nAssistant: Created!"


def _state(message):
    return {
        "mode": {"name": "Auto", "slug": "auto"}, "posts": [], "_turn_message": message,
        "_turn_tail": EARLIER, "_parsed_url": URL,
    }


def _count_rule():
    return _PLANNER_INSTRUCTION.split("## count & count_explicit", 1)[1].split("## archive_first", 1)[0]


def test_the_quote_is_asked_for_before_the_count_it_names():
    fields = list(PostPlan.model_fields)
    assert fields.index("count_quote") < fields.index("count") < fields.index("count_explicit")
    assert "FIRST" in PostPlan.model_fields["count_quote"].description
    assert "Make a post from this video" in PostPlan.model_fields["count_quote"].description


def test_the_count_rule_reads_a_post_from_a_link_turn_as_one():
    rule = " ".join(_count_rule().split())
    assert "Fill count_quote FIRST" in rule
    assert '"Make a post from this video <link>" and "<link> make a post from this video"' in rule
    assert "also after earlier turns that asked for other counts" in rule
    assert "A link with no word of quantity" in rule and "count=0" in rule
    # The correction keeps its default options, but only for a message with no source of its own.
    assert '"I meant that as a post" names the output kind' in rule
    assert "brings no source or topic of its own" in rule


@pytest.mark.parametrize("message, count, explicit, quote, expected", [
    (f"Make a post from this video {URL}", 1, True, "a post", 1),
    (f"{URL} make a post from this video", 1, True, "a post", 1),
    (f"make 2 posts from this video {URL}", 2, True, "2 posts", 2),
    (URL, 0, False, "", DEFAULT_COUNT),
    # The defect's shape: the flag and the quote left empty -> the default three.
    (f"Make a post from this video {URL}", 1, False, "", DEFAULT_COUNT),
])
def test_a_link_turns_count_after_earlier_turns(message, count, explicit, quote, expected):
    plan = PostPlan(
        brief="A standalone post from the video's ideas", sub_mode="FROM_LINK",
        count=count, count_explicit=explicit, count_quote=quote,
    )
    assert normalize_plan(_state(message), plan).total_posts == expected


def test_the_planners_raw_count_fields_are_logged(caplog):
    plan = PostPlan(brief="b", sub_mode="FROM_LINK", count=1, count_explicit=True, count_quote="a post")
    with caplog.at_level(logging.INFO, logger="app.agents.graph.pipeline.planner"):
        normalize_plan(_state(f"Make a post from this video {URL}"), plan)
    assert (
        "normalize_plan: planner count=1 explicit=True quote='a post' sub_mode=FROM_LINK"
        in caplog.text
    )
