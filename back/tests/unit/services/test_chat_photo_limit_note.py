"""The chat-photo limit note counts its words: LinkedIn Personal said
"takes 1 photos per post, so the first 1 were added"."""

from app.services.chat_attachments.attach import _limit_note, photo_limit, room_refusal


def test_a_one_photo_network_says_photo_and_only_the_first():
    # LinkedIn takes up to 20 images; Google Business Profile is the one-photo network.
    assert photo_limit("google_business") == 1
    assert _limit_note("google_business", 1, 1, [2]) == (
        "Google Business Profile takes 1 photo per post, so only the first was added; photo 2 left out."
    )
    assert _limit_note("google_business", 1, 0, [1, 2]) == (
        "Google Business Profile takes 1 photo per post and this post already has 1, so photos 1–2 were not added."
    )
    assert _limit_note("google_business", 1, 0, [3]) == (
        "Google Business Profile takes 1 photo per post and this post already has 1, so photo 3 was not added."
    )


def test_a_four_photo_network_counts_in_plural():
    assert _limit_note("x", 4, 4, [5, 6]) == "X takes 4 photos per post, so the first 4 were added; photos 5–6 left out."
    assert _limit_note("x", 4, 0, [1]) == "X takes 4 photos per post and this post already has 4, so photo 1 was not added."


def test_the_refusal_counts_too():
    class _Held:
        media_type, mime_type, file_size = "image", "image/png", 10

    assert room_refusal("google_business", [_Held()]).message == (
        "Google Business Profile takes 1 photo per post, and this post already has 1."
    )
    # LinkedIn takes up to 20 images, so the 20th joins and the 21st is refused.
    assert photo_limit("linkedin") == 20
    assert room_refusal("linkedin", [_Held()] * 19) is None
    assert room_refusal("linkedin", [_Held()] * 20).message == (
        "LinkedIn Personal takes 20 photos per post, and this post already has 20."
    )


def test_studio_photo_copy_and_image_offer_accept_each_servers_own_number_of_photos():
    from app.agents.graph.pipeline.image_offer_card import room_on
    from app.services.posts.media_url_rules import _Candidate
    from app.services.chat_attachments.attach import board_media_limit

    state = {"social_connection_id": "small", "social_connection_platform": "mastodon",
             "_social_connection_data": {"media_item_limit": 2},
             "_account_contexts": {"large": {"platform": "mastodon", "media_item_limit": 6}}}
    for account_id, cap in [("small", 2), ("large", 6)]:
        post = {"id": "post", "social_connection_id": account_id, "content_platform": "mastodon"}
        assert board_media_limit(state, post, "mastodon") == cap
        assert room_refusal("mastodon", [_Candidate()] * (cap - 1), max_items=cap) is None
        assert room_refusal("mastodon", [_Candidate()] * cap, max_items=cap).fields["limit"] == cap
        assert room_on(state, post, None, adding=cap - 1)[2] is False
        assert room_on(state, post, None, adding=cap)[2] is True


def test_preview_network_applies_its_own_image_rule_in_studio():
    from app.services.posts.media_url_rules import _Candidate

    assert room_refusal("instagram", [], _Candidate("image", "image/png", 10 * 1024**2)) is not None


def test_a_video_only_provider_takes_the_first_studio_video(monkeypatch):
    from dataclasses import replace

    from app.services.networks.base import NetworkProvider
    from app.services.networks.registry import PROVIDERS
    from app.services.posts.media_url_rules import _Candidate

    provider = NetworkProvider()
    provider.platform = "video_only"
    provider.label = "Video only"
    provider.media = replace(PROVIDERS["mastodon"].media, max_items_per_part=1, max_images=0, max_videos=1, max_gifs=0)
    monkeypatch.setitem(PROVIDERS, provider.platform, provider)
    assert room_refusal(provider.platform, [], _Candidate("video", "video/mp4")) is None


def test_image_offer_says_the_refusals_item_limit_on_a_mixed_album(monkeypatch):
    """A Threads post with 10 images + 10 videos is full at 20 items — the offer
    card says the attach route's limit and unit; a photos-only album keeps its wording."""
    from app.agents.graph.pipeline import image_offer_card, post_media
    from app.agents.graph.pipeline.image_offer_card import room_on
    from app.services.chat_attachments.attach import room_refusal

    post = {"id": "a", "content_platform": "threads", "placement": {"state": "draft"}}
    state = {"social_connection_platform": "threads", "posts": [post]}
    monkeypatch.setattr(image_offer_card, "_went_out", lambda *_a: False)
    mixed = [{"id": f"i{i}", "type": "image"} for i in range(10)] + [{"id": f"v{i}", "type": "video"} for i in range(10)]
    monkeypatch.setattr(post_media, "stashed", lambda _s: {"a": mixed})
    refusal = room_refusal("threads", [image_offer_card._stand_in(m) for m in mixed], image_offer_card._stand_in({}))
    _, line, refused = room_on(state, post, None)
    assert refused and f"takes {refusal.fields['limit']} items per post" in line and "images per post" not in line

    photos = [{"id": f"i{i}", "type": "image"} for i in range(20)]
    monkeypatch.setattr(post_media, "stashed", lambda _s: {"a": photos})
    _, line, refused = room_on(state, post, None)
    assert refused and "images per post" in line
