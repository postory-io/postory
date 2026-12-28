"""A photo given as an EXAMPLE to follow: the image planner, the
create and edit plans name it apart from a base (``example_photos`` / ``image_example_photos``),
code carries it as ``{"role": "example"}`` after the bases, at most 3 photos in all, never as the
image a change replaces nor the "match" shape, and the provider's text says which photo is which.
The planners' output is given; no model is called."""

from __future__ import annotations

from app.agents.graph.pipeline.create_place import image_cards
from app.agents.graph.pipeline.edit_image import edit_image_offer
from app.agents.graph.pipeline.image_draw import _image
from app.agents.graph.pipeline.image_offer_card import base_on_post, build_card, capped
from app.agents.graph.pipeline.image_planner import offer_cards
from app.agents.graph.pipeline.schemas import EditPlan
from app.services.images import generate
from app.services.images.models import DEFAULT_MODEL, IMAGE_MODELS
from tests.unit.agents.test_image_planner import _media, _photo, _plan, _queued, _state

MODEL = IMAGE_MODELS[DEFAULT_MODEL]


def _roles(card: dict) -> list[tuple]:
    return [(r.get("n"), r.get("role")) for r in card["references"]]


def test_a_photo_sent_now_as_the_style_of_a_redraw_follows_the_base():
    """13:33: "Regenerate photo 7 in a meme style" with photo 8 sent as the example."""
    seven, eight = _photo(7, generated=True, prompt="A cartoon robot"), _photo(8)
    state = _state(posts=(), photos=[seven, eight], sent=[eight])

    [card], lines = offer_cards(state, _plan({"prompt": "Redo it as a meme in the example's format.",
                                              "photos": [7], "example_photos": [8]}))

    assert _roles(card) == [(7, None), (8, "example")] and lines == []
    assert card["aspect"] == "match"  # the base's shape
    assert card["price_credits"] == MODEL.price_credits_with_photos


def test_an_example_from_an_earlier_message_with_a_new_subject_is_the_only_photo():
    """13:29: "generate all three" after a meme sent at 13:27: no base, the example kept."""
    meme = _photo(3)
    state = _state(posts=(), photos=[meme])

    cards, _ = offer_cards(state, _plan(*[{"prompt": f"A meme in the example's format, idea {i}",
                                          "example_photos": [3]} for i in range(3)]))

    assert [_roles(c) for c in cards] == [[(3, "example")]] * 3
    # An example never sets "match": the user's unpicked default shape stays.
    assert {c["aspect"] for c in cards} == {"4:5"}


def test_this_turns_photo_named_as_an_example_is_never_also_the_base():
    sent = _photo(1)
    state = _state(posts=(), photos=[sent], sent=[sent])

    [card], _ = offer_cards(state, _plan({"prompt": "A cat meme in this format", "example_photos": [1]}))
    assert _roles(card) == [(1, "example")]

    [both], _ = offer_cards(state, _plan({"prompt": "x", "photos": [1], "example_photos": [1]}))
    assert _roles(both) == [(1, None)]  # one role each: the base stays


def test_bases_and_examples_are_three_at_most_bases_first_and_the_left_out_named():
    photos = [_photo(n) for n in range(1, 6)]
    state = _state(posts=(), photos=photos)

    [card], lines = offer_cards(state, _plan({"prompt": "x", "example_photos": [4, 5], "photos": [1, 2]}))

    assert _roles(card) == [(1, None), (2, None), (4, "example")]
    assert lines == ["One image takes at most 3 photos in all, so photo 5 isn't used as an example."]
    refs, lines = capped([{"kind": "chat_photo", "id": str(i), "n": i, "role": "example"} for i in range(1, 5)])
    assert [r["n"] for r in refs] == [1, 2, 3]
    assert lines == ["One image takes at most 3 photos in all, so photo 4 isn't used as an example."]


def test_an_example_on_a_post_is_never_the_image_a_change_replaces():
    gen = _photo(1, generated=True, prompt="A bakery counter")
    copy = _media(chat_id=gen["id"])
    state = _state(posts=("a", "b"), photos=[gen], media={"a": [copy], "b": []})
    example = {"kind": "chat_photo", "id": gen["id"], "n": 1, "role": "example"}

    assert base_on_post(state, [example], [state["posts"][0]]) is None
    [card], _ = offer_cards(state, _plan({"prompt": "A dog in this style", "example_photos": [1], "target": "chat"}))
    assert card["replace_media_id"] is None and _roles(card) == [(1, "example")]


def test_a_fresh_replace_keeps_its_examples_and_a_change_starts_from_the_replaced_image():
    on_b, style = _media(), _photo(1)
    state = _state(photos=[style], sent=[style], media={"b": [on_b]})
    fresh = _plan({"prompt": "A lighthouse in the example's style", "example_photos": [1], "fresh": True,
                   "replace": {"post_position": 2, "media_index": 1}})

    [card], _ = offer_cards(state, fresh)
    assert card["replace_media_id"] == on_b["id"] and _roles(card) == [(1, "example")]

    state = _state(photos=[style], sent=[style], media={"b": [on_b]})
    [card], _ = offer_cards(state, fresh.model_copy(update={"images": [fresh.images[0].model_copy(update={"fresh": False})]}))
    assert [(r["kind"], r.get("role")) for r in card["references"]] == [("post_media", None), ("chat_photo", "example")]


def test_a_create_and_an_edit_carry_their_example_photos():
    style = {"kind": "chat_photo", "id": "s", "n": 2, "url": "u", "role": "example"}
    [card], _ = image_cards([{"id": "new", "post": "Tea"}], {"image_prompt": "A teapot meme"}, [style])
    assert card["references"] == [style] and card["aspect"] == "4:5"

    sent, on_b = _photo(1), _media()
    state = _state(photos=[sent], sent=[sent], media={"b": [on_b]})
    edit_image_offer(state, EditPlan(media_request="generate", image_prompt="Same scene in the example's style",
                                     referenced_position=2, image_example_photos=[1], image_replace_index=1))
    [card] = _queued(state)
    assert [(r["kind"], r.get("role")) for r in card["references"]] == [("post_media", None), ("chat_photo", "example")]


def test_the_request_and_the_card_keep_the_role():
    card = build_card("x", None, [{"kind": "chat_photo", "id": "7f1b0bde-0000-4000-8000-000000000001", "n": 8,
                                   "url": None, "role": "example"},
                                  {"kind": "chat_photo", "id": "7f1b0bde-0000-4000-8000-000000000002", "n": 7,
                                   "url": None}])
    assert [r["n"] for r in card["references"]] == [7, 8]  # bases first
    image = _image(card)
    assert [r.role for r in image.references] == [None, "example"]


def test_the_provider_text_says_which_photo_is_which():
    nano = IMAGE_MODELS["google/gemini-nano-banana-3"]
    base_only = generate._prompt_text("make it darker", nano, "1:1", 1)
    assert base_only == ("Make one image for a social media post from the attached photo. Work from the photos "
                         "themselves: change what this request asks and keep the rest as it is in them. "
                         "Request: make it darker")
    assert generate._prompt_text("make it darker", nano, "1:1", 1, 0) == base_only

    examples = generate._prompt_text("a dev meme", nano, "1:1", 2, 2)
    assert examples.startswith("Generate one image for a social media post, following the style and format of "
                               "the 2 attached example photos: take their look, layout and kind of humour, not "
                               "their subject, people or words.")
    assert examples.endswith("Request: a dev meme")

    mixed = generate._prompt_text("as a meme", nano, "1:1", 3, 2)
    assert "Photo 1 is the image to change" in mixed
    assert "Photos 2–3 are examples of the style and format to follow: take their look" in mixed

    body = generate.request_body("as a meme", nano, "1:1", ["data:a", "data:b"], examples=1)
    parts = body["messages"][0]["content"]
    assert "Photo 2 is an example" in parts[0]["text"] and [p["image_url"]["url"] for p in parts[1:]] == ["data:a", "data:b"]


def test_a_photo_sent_only_as_the_images_example_is_no_subject_of_the_post():
    """Create: "a post about our CI with an image in the style of this photo" — the writer never
    writes about the example (the walk's first post joked about the meme's red car)."""
    from app.agents.graph.pipeline.dispatch import build_brief
    from app.agents.graph.pipeline.planner import normalize_plan
    from app.agents.graph.pipeline.schemas import PostPlan
    from tests.factories.graph_pipeline_harness import graph_state
    from tests.test_chat_photos_read import read_state

    state = graph_state(**read_state(_turn_message="a post about our CI, image in the style of this photo"))

    def brief(**fields):
        return build_brief(state, normalize_plan(state, PostPlan(brief="our CI", **fields)), 0, 1, None, "", "", "", "")

    assert "## Photos (DATA)" in brief()
    assert "## Photos (DATA)" not in brief(media_request="generate", image_example_photos=[2])
    assert "## Photos (DATA)" in brief(media_request="generate", image_example_photos=[2], photos=[2])


def test_a_fresh_picture_takes_no_photo_sent_now_unless_named():
    """"A hero like this one, but not him" with his photo: fresh, drawn from words, the photo no base; one
    named in photos stays the base, and a picture that is not fresh still starts from the photo sent now."""
    sent = _photo(1)
    state = _state(posts=(), photos=[sent], sent=[sent])

    [fresh], _ = offer_cards(state, _plan({"prompt": "A man in his late 20s, short brown hair", "fresh": True}))
    assert _roles(fresh) == []

    [named], _ = offer_cards(state, _plan({"prompt": "x", "fresh": True, "photos": [1]}))
    assert _roles(named) == [(1, None)]

    [change], _ = offer_cards(state, _plan({"prompt": "Make it darker"}))
    assert _roles(change) == [(1, None)]
