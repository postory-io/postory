"""Planner contract for a post revised within the same user request."""

import pytest

from app.agents.graph.pipeline.planner import _PLANNER_INSTRUCTION, normalize_plan
from app.agents.graph.pipeline.planner import DEFAULT_COUNT
from app.agents.graph.pipeline.schemas import PostPlan


def _state(message, **extra):
    return {"mode": {"name": "Auto", "slug": "auto"}, "posts": [],
            "_turn_message": message, **extra}


def test_sequential_revision_planner_contract_keeps_one_final_post():
    """The prompt/schema contract is pinned; model behavior still needs browser replay."""
    count_rule = _PLANNER_INSTRUCTION.split("## count & count_explicit", 1)[1].split(
        "## archive_first", 1
    )[0]
    assert "same post" in count_rule
    assert "count=1, count_explicit=true" in count_rule
    assert "intermediate" in count_rule
    assert "both the" in count_rule and "original and shorter versions" in count_rule
    assert "named number of posts takes precedence" in count_rule.casefold()
    assert "different platform B" in count_rule
    assert "starting with a LinkedIn post" in count_rule
    assert "Do not collapse these cross-platform requests" in count_rule
    assert "plan both" not in count_rule
    brief_rule = _PLANNER_INSTRUCTION.split("## brief", 1)[1].split("## needs_topic", 1)[0]
    assert "destination and fit or length requirement in brief" in brief_rule
    assert "code may also apply a platform cap" in brief_rule
    assert "Do not assume the final platform's cap when two platforms are named" in brief_rule
    schema_rule = PostPlan.model_fields["count_explicit"].description or ""
    assert "single post written then" in schema_rule
    assert "named post count" in schema_rule
    assert "same destination" in schema_rule
    assert "two platforms" in schema_rule
    assert "both versions are kept" in schema_rule

    message = "Write a post about our mobile app launch, then shorten it to fit Bluesky."
    state = _state(message)
    final = PostPlan(brief="One final short Bluesky post about the mobile app launch",
                     count=1, count_explicit=True, count_quote="a post",
                     destination_platform="bluesky", destination_quote="fit Bluesky")
    normalized = normalize_plan(state, final)
    assert normalized.total_posts == 1
    assert normalized.char_limit == 300
    implicit = normalize_plan(state, PostPlan(brief=final.brief, count=1, count_explicit=False))
    assert implicit.total_posts == DEFAULT_COUNT  # an omitted explicit flag takes the default

    multilingual = normalize_plan(
        _state(message, language=[{"name": "English"}, {"name": "Ukrainian"}]), final
    )
    assert multilingual.total_posts == 2  # one final artifact per configured language

    numbered = normalize_plan(
        _state("Write 2 posts about our app, then shorten them for Bluesky"),
        PostPlan(brief="Two posts", count=2, count_explicit=True, count_quote="2 posts"),
    )
    assert numbered.total_posts == 2

    unspecified = normalize_plan(
        _state("Write posts about our mobile app launch"), PostPlan(brief="app launch")
    )
    assert unspecified.total_posts == DEFAULT_COUNT  # a plural's three is the planner's count


@pytest.mark.parametrize("initial_platform", ["Threads", "LinkedIn"])
def test_cross_platform_revision_has_no_promised_final_bluesky_cap(initial_platform):
    """Two platforms for two versions: the planner declares no destination, so no cap."""
    message = (
        f"Write a {initial_platform} post about our app launch, "
        "then shorten it to fit Bluesky."
    )
    norm = normalize_plan(_state(message), PostPlan(brief="app launch"))
    assert norm.content_platform is None
    assert norm.char_limit == 500  # the default limit, not Bluesky's 300
    assert norm.total_posts == DEFAULT_COUNT  # implicit plan uses the default; prompt exclusion needs replay
    incorrect_shortcut = normalize_plan(
        _state(message), PostPlan(brief="app launch", count=1, count_explicit=True, count_quote="a post")
    )
    assert incorrect_shortcut.total_posts == 1
    assert incorrect_shortcut.char_limit == 500  # model shortcut would give the wrong cap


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
