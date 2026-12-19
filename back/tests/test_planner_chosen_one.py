"""'Pick the strongest angle yourself and write it up: <link>' is one post.

The create planner (Haiku 5.5) returned count=0 with no count_quote for a request that
asks it to choose ONE angle and write it, and the turn made (and charged) the default
three posts. The count rule now names a single chosen angle/idea as a request for one
post, quoting the words that name the one. These tests script the planner's decision
(fakes only): the model's reading itself is proven by hand on the real model.
"""

import pytest

from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.planner import DEFAULT_COUNT
from app.agents.graph.pipeline.planner_prompt import _PLANNER_INSTRUCTION
from app.agents.graph.pipeline.schemas import PostPlan

URL = "https://www.youtube.com/watch?v=UF8uR6Z6KLc"


def _state(message, url=URL):
    return {
        "mode": {"name": "Auto", "slug": "auto"}, "posts": [], "_turn_message": message,
        "_turn_tail": "", "_parsed_url": url,
    }


def _count_rule():
    return _PLANNER_INSTRUCTION.split("## count & count_explicit", 1)[1].split("## archive_first", 1)[0]


def test_the_count_rule_reads_one_chosen_angle_as_one_post():
    rule = " ".join(_count_rule().split())
    assert "CHOOSE ONE thing and write it is also a request for one post" in rule
    assert '"pick the strongest angle yourself and write it up"' in rule
    assert 'count_quote the words naming the one ("the strongest angle")' in rule
    # A plural choice keeps its number or the default.
    assert '"pick the best angles", "a few angles", "the 3 best angles"' in rule
    assert "count=N for a named number, else count=0" in rule
    assert "'the strongest angle'" in PostPlan.model_fields["count_quote"].description


@pytest.mark.parametrize("message, url, sub_mode, count, explicit, quote, expected", [
    (f"pick the strongest angle yourself and write it up: {URL}", URL, "FROM_LINK",
     1, True, "the strongest angle", 1),
    ("pick the best angle on remote work and write it up", None, "CREATE",
     1, True, "the best angle", 1),
    (f"pick the 3 best angles and write them: {URL}", URL, "FROM_LINK",
     3, True, "3 best angles", 3),
    # The defect's shape: no count read from the message -> the default.
    (f"pick the strongest angle yourself and write it up: {URL}", URL, "FROM_LINK",
     0, False, "", DEFAULT_COUNT),
])
def test_a_chosen_angles_count_reaches_the_plan(message, url, sub_mode, count, explicit, quote, expected):
    plan = PostPlan(
        brief="A post on the source's strongest angle", sub_mode=sub_mode,
        count=count, count_explicit=explicit, count_quote=quote,
    )
    assert normalize_plan(_state(message, url), plan).total_posts == expected
