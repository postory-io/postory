"""A photo given as an EXAMPLE of what to make never goes on the new post (QA of:
a meme sent with "make a joke like this for IT people" went onto the post under a different joke).
``image_example_photos`` names it whether or not an image is drawn; the writer reads it as an example
to follow; a drawn carousel sends it to its slides as role example. The plans are given; no model is called."""

from __future__ import annotations

import asyncio

from app.agents.graph.pipeline import post_photos
from app.agents.graph.pipeline.carousel_draw import deck_refs
from tests.unit.agents.test_image_planner import _photo, _state


def _create(monkeypatch, sent: list[int], fields: dict) -> list[int]:
    """The photo numbers a create turn put on its post."""
    named: list = []
    monkeypatch.setattr(post_photos, "this_turn_numbers", lambda state: sent)
    monkeypatch.setattr(post_photos, "chosen_photos",
                        lambda state, numbers: (named.extend(numbers) or [(n, f"id{n}") for n in numbers], []))
    monkeypatch.setattr(post_photos, "_attach", lambda *a: [])
    posts = [{"id": "a", "post": "A"}]
    asyncio.run(post_photos.attach_create_photos({"_user_id": "u", "posts": posts}, posts, fields))
    return named


def test_an_example_photo_stays_off_the_post_with_no_image_drawn(monkeypatch):
    assert _create(monkeypatch, [1], {"photos": [], "image_example_photos": [1]}) == []
    assert _create(monkeypatch, [1], {"photos": [], "image_example_photos": [1], "media_request": "generate"}) == []
    # Sent with an ordinary photo: only that one goes on.
    assert _create(monkeypatch, [1, 2], {"photos": [], "image_example_photos": [2]}) == [1]


def test_a_photo_sent_for_the_post_still_goes_on_it(monkeypatch):
    """"Write a post about this photo": the planner may name it or leave photos empty."""
    assert _create(monkeypatch, [1], {"photos": []}) == [1]
    assert _create(monkeypatch, [1], {"photos": [1]}) == [1]


def test_an_edits_photo_fallback_leaves_out_the_example(monkeypatch):
    from app.agents.graph.pipeline import edit_image, edit_planner_recovery
    from app.agents.graph.pipeline.schemas import EditPlan

    named: list = []
    monkeypatch.setattr(post_photos, "this_turn_numbers", lambda state: [1, 2])
    monkeypatch.setattr(post_photos, "chosen_photos", lambda state, numbers: (named.extend(numbers) or [], []))
    monkeypatch.setattr(post_photos, "_live_numbers", lambda state: {1: "id1", 2: "id2"})
    monkeypatch.setattr(edit_planner_recovery, "position_not_found", lambda state, plan: None)
    monkeypatch.setattr(edit_image, "image_target", lambda state, plan, generated=True: state["posts"][0])
    state = {"_user_id": "u", "posts": [{"id": "a", "post": "A"}]}
    asyncio.run(post_photos.edit_attach_photos(state, EditPlan(photo_to_post=True, image_example_photos=[2])))
    assert named == [1]


def _roles(refs: list[dict]) -> list[tuple]:
    return [(r.get("n"), r.get("role")) for r in refs]


def test_a_drawn_carousel_sends_its_example_photo_to_every_slide():
    example = _photo(1)
    state = _state(posts=(), photos=[example], sent=[example])

    cover, followers, lines = deck_refs(state, {"image_example_photos": [1]}, 3)

    assert _roles(cover) == [(1, "example")] and _roles(followers) == [(1, "example")] and lines == []


def test_a_carousels_bases_come_first_and_the_cap_names_what_is_left_out():
    photos = [_photo(n) for n in (1, 2, 3)]
    state = _state(posts=(), photos=photos)

    cover, followers, lines = deck_refs(state, {"image_photos": [1], "image_example_photos": [2, 3]}, 2)

    assert _roles(cover) == [(1, None), (2, "example")]
    assert _roles(followers) == [(1, None)]  # the cover takes the follower's other place
    assert lines == ["A slide takes at most 2 photos in all, so photo 3 isn't used as an example.",
                     "Slides 2 on start from the cover, so photo 2 is used for the cover only."]


def test_the_writer_reads_an_example_as_one_to_follow_with_no_image_drawn():
    from app.agents.graph.pipeline.dispatch import build_brief
    from app.agents.graph.pipeline.planner import normalize_plan
    from app.agents.graph.pipeline.schemas import PostPlan
    from tests.factories.graph_pipeline_harness import graph_state
    from tests.test_chat_photos_read import read_state

    state = graph_state(**read_state(_turn_message="make a joke like this for IT people"))

    def brief(**fields):
        return build_brief(state, normalize_plan(state, PostPlan(brief="an IT joke", **fields)), 0, 1, None,
                           "", "", "", "")

    text = brief(image_example_photos=[2])
    assert "## Example to follow (DATA)" in text and "## Photos (DATA)" not in text
    assert "photo 2 as an EXAMPLE" in text and "never copy its words" in text
    assert "<example_photos>" in text  # its notes, wrapped as data
    assert "## Example to follow" not in brief()


def test_a_meme_drawn_like_the_example_and_its_caption_tell_one_joke():
    """The walk: the caption joked about backups, the meme drawn beside it about Friday deploys."""
    from app.agents.graph.pipeline.dispatch import build_brief
    from app.agents.graph.pipeline.planner import normalize_plan
    from app.agents.graph.pipeline.schemas import PostPlan
    from tests.factories.graph_pipeline_harness import graph_state
    from tests.test_chat_photos_read import read_state

    state = graph_state(**read_state(_turn_message="make a joke like this for IT people"))
    drawn = dict(media_request="generate", image_quote="like this", image_example_photos=[2],
                 image_prompt="A two-panel meme: dreading tests, loving Friday deploys")

    def brief(index=0, **fields):
        return build_brief(state, normalize_plan(state, PostPlan(brief="an IT joke", **fields)), index, 2, None,
                           "", "", "", "")

    text = brief(**drawn)
    assert "## The picture drawn for this post" in text and "loving Friday deploys" in text
    assert "## The picture drawn" not in brief(1, **drawn)  # the picture goes on the first post
    assert "## The picture drawn" not in brief(**{**drawn, "image_example_photos": []})
