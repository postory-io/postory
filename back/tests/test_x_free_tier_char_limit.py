"""A free (unverified) X account gets X's 280-character hard limit."""

import pytest

from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.tools.post_limits import (
    content_platform_for_turn, is_free_x_account, platform_cap_note, resolve_char_limit,
    set_turn_destination, x_account_limit,
)
from app.agents.tools.thread_limits import thread_part_cap

X_CAP = (280, "X platform limit (280 chars)")


def _state(platform="x", verified_type="none", message="Write a post about pricing", **extra):
    state = {"mode": {"name": "Auto", "slug": "auto"}, "posts": [], "_turn_message": message,
             "social_connection_platform": platform}
    if verified_type is not ...:
        state["_social_connection_data"] = {"verified_type": verified_type}
    state.update(extra)
    return state


@pytest.mark.parametrize("verified_type", ["none", None, ..., "NONE"])
def test_free_x_without_limit_is_hard_capped_at_280(verified_type):
    state = _state(verified_type=verified_type)
    assert is_free_x_account(state)
    assert resolve_char_limit(state) == X_CAP
    norm = normalize_plan(state, PostPlan(brief="pricing"))
    assert (norm.char_limit, norm.char_limit_desc) == X_CAP
    assert norm.char_limit_is_default is False


def test_free_x_config_500_is_capped():
    assert resolve_char_limit(_state(char_limit=500)) == X_CAP


def test_free_x_user_typed_400_is_capped_with_note():
    state = _state(message="Write a post about pricing, 400 characters")
    plan = PostPlan(brief="pricing", length_counts="post_characters", user_char_limit=400, char_limit_quote="400 characters")
    norm = normalize_plan(state, plan)
    assert (norm.char_limit, norm.char_limit_desc) == X_CAP
    note = platform_cap_note(state, 400, norm.char_limit, norm.content_platform)
    assert note == "X allows 280 characters per post, so it stays under 280 instead of 400."


def test_free_x_twitter_alias_is_capped():
    assert resolve_char_limit(_state(platform="twitter")) == X_CAP


@pytest.mark.parametrize("verified_type", ["blue", "business", "government"])
def test_premium_x_has_no_ceiling_and_keeps_the_user_limit(verified_type):
    state = _state(verified_type=verified_type)
    assert not is_free_x_account(state)
    norm = normalize_plan(state, PostPlan(brief="pricing"))
    assert (norm.char_limit, norm.char_limit_is_default, norm.delivery_limit) == (None, False, 25000)
    state["_turn_message"] = "Write it, 400 characters"
    plan = PostPlan(brief="pricing", length_counts="post_characters", user_char_limit=400, char_limit_quote="400 characters")
    assert normalize_plan(state, plan).char_limit == 400


def test_premium_basic_x_gets_25000_free_x_gets_280():
    """Premium Basic has no badge (verified_type none), only X's subscription_type:
    the X provider gives it 25,000, so Studio no longer caps it at 280."""
    basic = _state(verified_type="none")
    basic["_social_connection_data"]["subscription_type"] = "Basic"
    assert x_account_limit(basic) == 25000
    assert not is_free_x_account(basic)
    assert resolve_char_limit(basic) == (None, None)
    assert resolve_char_limit(basic, 2000) == (2000, "user-requested (2000 chars)")
    norm = normalize_plan(basic, PostPlan(brief="pricing"))
    assert (norm.char_limit, norm.char_limit_is_default, norm.delivery_limit) == (None, False, 25000)
    basic["posts"] = [{"id": "p1", "parts": ["a", "b"]}]
    assert thread_part_cap(basic, "p1") == (None, None)

    free = _state(verified_type="none")
    free["_social_connection_data"]["subscription_type"] = "None"
    assert x_account_limit(free) == 280
    assert resolve_char_limit(free) == X_CAP
    free["posts"] = [{"id": "p1", "parts": ["a", "b"]}]
    assert thread_part_cap(free, "p1") == (280, "x")


def test_x_account_limit_is_none_off_x():
    assert x_account_limit(_state(platform="threads")) is None
    assert x_account_limit(_state(platform=None, verified_type=...)) is None


@pytest.mark.parametrize("platform,limit", [("threads", 500), ("bluesky", 300)])
def test_threads_and_bluesky_unchanged(platform, limit):
    state = _state(platform=platform, verified_type="none")
    assert resolve_char_limit(state, 600)[0] == limit
    assert normalize_plan(state, PostPlan(brief="pricing")).char_limit == limit


def test_x_content_platform_on_threads_account_gets_threads_cap_only():
    state = _state(platform="threads", verified_type="none", message="Write a post for X, 600 chars")
    set_turn_destination(state, "x", state["_turn_message"])
    assert content_platform_for_turn(state) == "x"
    assert resolve_char_limit(state, 600, content_platform_for_turn(state)) == (
        500, "Threads platform limit (500 chars)")


def test_x_destination_without_account_caps_nothing():
    state = _state(platform=None, verified_type=..., message="Write a tweet, 400 characters")
    set_turn_destination(state, "x", state["_turn_message"])
    assert resolve_char_limit(state, 400, content_platform_for_turn(state))[0] == 400


def test_free_x_account_and_bluesky_destination_take_the_lower_cap():
    state = _state(message="Adapt it for Bluesky")
    set_turn_destination(state, "bluesky", state["_turn_message"])
    assert resolve_char_limit(state, None, content_platform_for_turn(state)) == X_CAP


def test_connection_state_carries_verified_type(monkeypatch):
    import app.services.session_connection_state as connection_state
    import app.services.voice_corpus as voice_corpus

    monkeypatch.setattr(voice_corpus, "voice_corpus_counts", lambda db, conn: (0, 0))
    monkeypatch.setattr(connection_state, "get_resolved_bio", lambda conn: "bio")
    monkeypatch.setattr(connection_state, "has_feature", lambda user, feature: False)

    class Conn:
        enriched_bio = writer_instructions = posting_language = posting_language_at = None
        posting_language_source = None
        voice_matching_enabled = False
        verified_type = "none"
        subscription_type = "Basic"

    data = connection_state.build_social_connection_state(None, Conn(), object())
    assert (data["verified_type"], data["subscription_type"]) == ("none", "Basic")
    # The block a session seeds is what the Studio limit path reads.
    assert x_account_limit({"social_connection_platform": "x", "_social_connection_data": data}) == 25000
