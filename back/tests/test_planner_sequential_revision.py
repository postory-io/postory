"""A post revised within the same user request: what code makes of the plan."""

import pytest

from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.schemas import PostPlan


def _state(message, **extra):
    return {"mode": {"name": "Auto", "slug": "auto"}, "posts": [],
            "_turn_message": message, **extra}


def test_a_post_shortened_for_a_network_is_one_final_post_at_its_cap():
    message = "Write a post about our mobile app launch, then shorten it to fit Bluesky."
    state = _state(message)
    final = PostPlan(brief="One final short Bluesky post about the mobile app launch",
                     count=1, count_explicit=True, count_quote="a post",
                     destination_platform="bluesky", destination_quote="fit Bluesky")
    normalized = normalize_plan(state, final)
    assert normalized.total_posts == 1
    assert normalized.char_limit == 300

    multilingual = normalize_plan(
        _state(message, language=[{"name": "English"}, {"name": "Ukrainian"}]), final
    )
    assert multilingual.total_posts == 2  # one final artifact per configured language

    numbered = normalize_plan(
        _state("Write 2 posts about our app, then shorten them for Bluesky"),
        PostPlan(brief="Two posts", count=2, count_explicit=True, count_quote="2 posts"),
    )
    assert numbered.total_posts == 2


def test_cross_platform_revision_has_no_promised_final_bluesky_cap():
    """Two platforms for two versions: the planner declares no destination, so no cap."""
    message = "Write a LinkedIn post about our app launch, then shorten it to fit Bluesky."
    norm = normalize_plan(_state(message), PostPlan(brief="app launch"))
    assert norm.content_platform is None
    assert norm.char_limit == 500  # the default limit, not Bluesky's 300


def _x_post_state(message, **extra):
    from app.agents.graph.pipeline.regeneration import REGENERATE_IDS_KEY
    post = {"id": "p1", "post": "A short X post about tea.", "content_platform": "x"}
    return _state(message, posts=[post], **{REGENERATE_IDS_KEY: ["p1"]}, **extra)


@pytest.mark.parametrize("selected", [None, "p1"])
def test_typed_regeneration_keeps_target_post_platform(selected):
    """"Make it shorter" of an X post keeps it an X post, selected or not."""
    stale = PostPlan(brief="shorter", destination_platform="x", destination_quote="X post")
    norm = normalize_plan(_x_post_state("Make it shorter.", selected_post_id=selected), stale)
    assert norm.content_platform == "x"


def test_typed_regeneration_platform_named_this_turn_wins():
    plan = PostPlan(brief="shorter", destination_platform="bluesky", destination_quote="for Bluesky")
    norm = normalize_plan(_x_post_state("Make it shorter for Bluesky."), plan)
    assert norm.content_platform == "bluesky"
    assert norm.char_limit == 300


def test_typed_regeneration_of_mixed_platforms_keeps_none():
    from app.agents.graph.pipeline.regeneration import REGENERATE_IDS_KEY
    posts = [{"id": "p1", "post": "a", "content_platform": "x"},
             {"id": "p2", "post": "b", "content_platform": "threads"}]
    state = _state("Make them shorter.", posts=posts, **{REGENERATE_IDS_KEY: ["p1", "p2"]})
    assert normalize_plan(state, PostPlan(brief="shorter")).content_platform is None
