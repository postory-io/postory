"""The agent's finished video prompt (the Video Director skill, ``prompt_as_is``): its lines kept on the offer card, up
to the longest any model takes, and flagged so no writer rewrites it; a plain ask still reads as one line."""
from app.agents.graph.pipeline.video_offer_card import build_card

SCENE = "[GOAL]\nCreate a 15-second scene.\n\n\n\n[STAGE 1 | 0-4 SECONDS | ARRIVAL]\nCamera:   low and wide."


def test_a_finished_prompt_keeps_its_lines_and_is_flagged():
    card, _ = build_card(prompt=SCENE, model="bytedance/seedance-2.6", seconds=15, prompt_as_is=True)
    assert card["video"]["prompt"] == ("[GOAL]\nCreate a 15-second scene.\n\n[STAGE 1 | 0-4 SECONDS | ARRIVAL]\n"
                                       "Camera: low and wide.")
    assert card["video"]["prompt_as_is"] is True


def test_a_long_scene_passes_the_old_2000_bound():
    card, _ = build_card(prompt="x " * 4000, model="bytedance/seedance-2.6", seconds=15, prompt_as_is=True)
    assert len(card["video"]["prompt"]) > 2000


def test_a_plain_ask_is_one_line_and_not_flagged():
    card, _ = build_card(prompt=SCENE, model="bytedance/seedance-2.6", seconds=15)
    assert "\n" not in card["video"]["prompt"] and "prompt_as_is" not in card["video"]
