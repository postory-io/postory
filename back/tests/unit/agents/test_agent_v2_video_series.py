"""The Video Director in every turn of a video chat, with its videos in parts — and in no other chat."""

from __future__ import annotations

from app.agents.graph.agent_v2.video_series import SERIES_KEY, series_lines, video_block, video_chat
from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
from app.agents.shared.turn_skills import SKILLS_USED_LOG_KEY
from app.services.video_director import INSTRUCTIONS, VIDEO_DIRECTOR_SLUG


def _video_card() -> dict:
    return {ACTION_CARDS_LOG_KEY: [{"cards": [{"kind": "video_offer", "video": {"model": "m"}}]}]}


def test_only_a_chat_with_a_video_card_or_the_director_taken_is_a_video_chat():
    assert not video_chat({}) and not video_chat(None)
    assert not video_chat({ACTION_CARDS_LOG_KEY: [{"cards": [{"kind": "image", "image": {}}]}]})
    assert video_chat(_video_card())
    assert video_chat({SKILLS_USED_LOG_KEY: [{"skills": [{"slug": VIDEO_DIRECTOR_SLUG}]}]})


def test_the_director_body_goes_in_a_video_chat_only_with_its_parts_and_their_state():
    assert video_block({}) == "" and video_block({SKILLS_USED_LOG_KEY: [{"skills": [{"slug": "other"}]}]}) == ""
    plain = video_block(_video_card())
    assert INSTRUCTIONS in plain and "Videos in parts" not in plain
    state = {**_video_card(), SERIES_KEY: {"series": [{"title": "Morning", "of": 3, "parts": [
        {"part": 1, "status": "made", "video_n": 2}, {"part": 2, "status": "offered", "video_n": None}]}]}}
    block = video_block(state)
    assert "Videos in parts" in block
    assert ('- "Morning", 3 parts: part 1: made, Video 2; part 2: its card is offered, not generated yet; '
            "part 3: not offered yet.") in block


def test_series_lines_name_an_untitled_video_and_a_failed_part():
    [line] = series_lines([{"title": "", "of": 2, "parts": [{"part": 1, "status": "failed", "video_n": None},
                                                             {"part": 2, "status": "making", "video_n": None}]}])
    assert line == '- "Untitled", 2 parts: part 1: failed (nothing charged); part 2: being made.'


def test_each_parts_prompt_is_shown_to_copy_a_made_one_as_sent():
    lines = series_lines([{"title": "M", "of": 2, "parts": [
        {"part": 1, "status": "made", "video_n": 1, "prompt": "@maria opens the laptop"},
        {"part": 2, "status": "offered", "video_n": None, "prompt": "@maria pours the grounds"}]}])
    assert lines[1:] == ["  part 1 as sent:\n@maria opens the laptop", "  part 2 as offered:\n@maria pours the grounds"]
