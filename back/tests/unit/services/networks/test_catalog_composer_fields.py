"""The catalog says what the composer needs to draw any network without its own
code (stage 6): order, how parts go out, a first comment, the kinds of
post and the media each takes, the formatting, and which settings have no
default."""

from __future__ import annotations

import json
from typing import Literal

import pytest

from app.schemas.networks import NetworksResponse
from app.services.networks.base import Capabilities, MediaRules, NetworkProvider, TextRules
from app.services.networks.catalog import networks_catalog
from app.services.networks.registry import PROVIDERS, describe
from app.services.networks.settings_models import NO_DEFAULT, NetworkSettings


def test_each_provider_says_its_order_parts_first_comment_and_formatting():
    rows = {p: (d["order"], d["thread_mode"], d["first_comment"], d["formatting"])
            for p, d in ((name, describe(name)) for name in PROVIDERS)}
    assert rows == {
        "x": (10, "thread", True, "unicode"),
        "threads": (20, "thread", True, "unicode"),
        "bluesky": (30, "thread", True, "unicode"),
        "linkedin": (40, "none", False, "unicode"),
        "instagram": (45, "comment", True, "plain"),
        "facebook": (50, "comment", True, "plain"),
        "tiktok": (60, "none", False, "plain"),
        "youtube": (65, "none", False, "plain"),
        "pinterest": (70, "none", False, "plain"),
        "snapchat": (75, "none", False, "plain"),
        "google_business": (80, "none", False, "plain"),
        "mastodon": (90, "thread", True, "unicode"),
        "telegram": (100, "thread", True, "unicode"),
        "discord": (105, "thread", True, "unicode"),
    }


def test_each_provider_says_what_goes_before_its_handle():
    """A Facebook Page and a LinkedIn member are named bare; a handle gets "@"."""
    assert {name: describe(name)["handle_prefix"] for name in PROVIDERS} == {
        "x": "@", "threads": "@", "bluesky": "@", "linkedin": "", "instagram": "@", "facebook": "", "tiktok": "@",
        "pinterest": "@", "snapchat": "@", "google_business": "",
        "mastodon": "@",
        "youtube": "@",
        "telegram": "@",
        "discord": "",
    }


def test_the_catalog_lists_the_networks_in_their_order():
    # No user: the public networks; Google Business Profile and Snapchat are in preview.
    # Mastodon is public from the start (no app review), Telegram and Discord too;
    # YouTube since Google verified its scopes; Instagram and Facebook since Meta's approval;
    # TikTok since its app review.
    assert [n["platform"] for n in networks_catalog()["networks"]] == [
        "x", "threads", "bluesky", "linkedin", "instagram", "facebook", "tiktok",
        "youtube", "pinterest",
        "mastodon",
        "telegram",
        "discord",
    ]
    admin = type("Admin", (), {"is_admin": True})()
    assert [n["platform"] for n in networks_catalog(admin)["networks"]] == [
        "x", "threads", "bluesky", "linkedin", "instagram", "facebook", "tiktok", "youtube",
        "pinterest", "snapchat", "google_business",
        "mastodon",
        "telegram",
        "discord",
    ]


def test_parts_go_out_only_where_the_thread_capability_is():
    """``thread_mode`` and the thread capability never disagree."""
    for provider in PROVIDERS.values():
        assert (provider.thread_mode != "none") == (provider.capabilities.thread != "unsupported"), provider.platform


def test_a_post_type_carries_what_the_media_rules_allow():
    types = {name: describe(name)["post_types"] for name in PROVIDERS}
    assert types["x"] == [{"id": "post", "label": "Post", "media_required": False,
                           "media_kinds": ["image", "gif", "video"], "max_items": 20, "title_field": None,
                           "min_items": 0, "caption": True, "comments": True, "frame": "auto", "image_aspect": None,
                           "max_video_bytes": None, "max_video_seconds": None, "required_kind": None}]
    assert types["threads"][0]["media_kinds"] == ["image", "video"]
    assert types["threads"][0]["max_items"] == 20
    assert types["bluesky"][0]["media_kinds"] == ["image", "video"]
    assert (types["linkedin"][0]["media_kinds"], types["linkedin"][0]["max_items"]) == (["image", "video"], 20)
    # Instagram: media on every kind; a carousel up to 20 (Meta's docs); a reel one video.
    ig = {t["id"]: t for t in types["instagram"]}
    assert list(ig) == ["post", "carousel", "reel", "story"]
    assert all(t["media_required"] for t in ig.values())
    assert ig["carousel"]["max_items"] == 20 and ig["reel"]["media_kinds"] == ["video"]
    fb = {t["id"]: t for t in types["facebook"]}
    assert list(fb) == ["post", "reel"] and not fb["post"]["media_required"]


def test_a_post_type_says_how_the_composer_previews_and_checks_it():
    """What S5's preview and problem list read: the frame, the caption, comments,
    a carousel's floor and the feed photo's shape (``instagram`` spec constants)."""
    from app.services.networks import instagram

    ig = {t["id"]: t for t in describe("instagram")["post_types"]}
    feed = [instagram.FEED_ASPECT_MIN, instagram.FEED_ASPECT_MAX]
    assert (ig["post"]["image_aspect"], ig["carousel"]["image_aspect"]) == (feed, feed)
    assert ig["carousel"]["min_items"] == instagram.CAROUSEL_MIN_ITEMS
    assert (ig["reel"]["frame"], ig["story"]["frame"], ig["post"]["frame"]) == ("vertical", "vertical", "auto")
    assert (ig["story"]["caption"], ig["story"]["comments"]) == (False, False)
    assert all(t["caption"] and t["comments"] for k, t in ig.items() if k != "story")
    fb = {t["id"]: t for t in describe("facebook")["post_types"]}
    assert (fb["post"]["frame"], fb["reel"]["frame"], fb["post"]["image_aspect"]) == ("auto", "vertical", None)


def test_each_network_says_its_preview_layout():
    """Instagram previews media first; every other network its text first (the default)."""
    layouts = {name: describe(name)["preview_layout"] for name in PROVIDERS}
    assert layouts == {"x": "feed_text", "threads": "feed_text", "bluesky": "feed_text",
                       "linkedin": "feed_text", "instagram": "media_first", "facebook": "feed_text", "tiktok": "media_first",
                       "pinterest": "media_first", "snapchat": "media_first", "google_business": "feed_text",
                       "mastodon": "feed_text", "telegram": "feed_text", "discord": "feed_text", "youtube": "media_first"}
    assert NetworkProvider.preview_layout == "feed_text"


def test_the_post_type_settings_pick_their_widgets():
    """The post type is the composer's type picker, Instagram's collaborators a username list."""
    ig = describe("instagram")["settings_schema"]["properties"]
    assert (ig["post_type"]["x-postory-widget"], ig["collaborators"]["x-postory-widget"]) == ("post_type", "usernames")
    assert describe("facebook")["settings_schema"]["properties"]["post_type"]["x-postory-widget"] == "post_type"


def test_a_post_type_setting_names_the_network_post_types():
    """The ``post_type`` setting takes exactly the ids ``post_types()`` lists."""
    for name, provider in PROVIDERS.items():
        field = provider.settings_schema()["properties"].get("post_type")
        if field is not None:
            assert field["enum"] == [t.id for t in provider.post_types()], name


def test_no_live_setting_lacks_a_default():
    """A field the user must pick (``x-postory-no-default``: Pinterest's board,
    YouTube's title, privacy and "made for kids") is optional in the model, so a
    draft saves without it; a choice from the user's own account
    (``account_choice``) reads its list from ``x-postory-options``."""
    for name, provider in PROVIDERS.items():
        schema = describe(name)["settings_schema"]
        for field, spec in schema["properties"].items():
            if not spec.get(NO_DEFAULT):
                continue
            if spec.get("x-postory-widget") == "account_choice":
                assert "{connection_id}" in spec.get("x-postory-options", ""), (name, field)
            assert field not in schema.get("required", []), (name, field)
        provider.validate_settings({})
    assert describe("pinterest")["settings_schema"]["properties"]["board_id"][NO_DEFAULT] is True
    youtube = describe("youtube")["settings_schema"]["properties"]
    assert {f for f, spec in youtube.items() if spec.get(NO_DEFAULT)} == {"title", "privacy_status", "made_for_kids"}
    gbp = describe("google_business")["settings_schema"]["properties"]
    assert {f for f, spec in gbp.items() if spec.get(NO_DEFAULT)} == {
        "call_to_action_url", "event_title", "event_start", "event_end",
    }
    assert gbp["event_end"]["x-postory-after"] == "event_start"


class _VideoOnlySettings(NetworkSettings):
    privacy: Literal["public", "friends", "private"]
    allow_comments: bool = False


class _VideoOnly(NetworkProvider):
    """A TikTok-like network: video required, no parts, privacy picked by the user."""

    platform = "fixture_video"
    label = "Fixture Video"
    order = 50
    text = TextRules(counting="code_points", limit=2200)
    media = MediaRules(max_items_per_part=1, max_images=0, max_videos=1, max_gifs=0, mix_images_and_video=False)
    capabilities = Capabilities()
    settings_model = _VideoOnlySettings

    def post_types(self):
        from app.services.networks.base import PostType

        return (PostType(id="video", label="Video", media_required=True, media_kinds=("video",), max_items=1),)


def test_a_required_setting_with_no_default_is_marked_and_the_descriptor_validates(monkeypatch):
    provider = _VideoOnly()
    schema = provider.settings_schema()
    assert schema["properties"]["privacy"][NO_DEFAULT] is True
    assert NO_DEFAULT not in schema["properties"]["allow_comments"]
    assert schema["required"] == ["privacy"]

    monkeypatch.setitem(PROVIDERS, provider.platform, provider)
    out = describe(provider.platform)
    assert (out["thread_mode"], out["first_comment"], out["formatting"]) == ("none", False, "plain")
    assert out["post_types"] == [{"id": "video", "label": "Video", "media_required": True,
                                  "media_kinds": ["video"], "max_items": 1, "title_field": None,
                                  "min_items": 0, "caption": True, "comments": True, "frame": "auto", "image_aspect": None,
                           "max_video_bytes": None, "max_video_seconds": None, "required_kind": None}]
    body = NetworksResponse.model_validate(networks_catalog())
    assert [n.platform for n in body.networks] == [
        "x", "threads", "bluesky", "linkedin", "instagram", "facebook", "fixture_video", "tiktok",
        "youtube", "pinterest",
        "mastodon",
        "telegram",
        "discord",
    ]


@pytest.mark.parametrize("field", ["order", "thread_mode", "preview_layout", "first_comment", "post_types", "formatting"])
def test_the_response_model_carries_each_new_field(field):
    body = NetworksResponse.model_validate(networks_catalog()).model_dump(mode="json")
    assert all(field in n for n in body["networks"])


def test_a_delivery_names_its_post_type_where_the_network_has_several():
    from types import SimpleNamespace

    from app.services.networks.catalog import delivery_post_type

    post = SimpleNamespace(per_connection_settings={"c1": {"post_type": "reel"}})
    # The send's frozen settings win, then the stored one, then the network's first.
    assert delivery_post_type("instagram", [{"text": "", "network_settings": {"post_type": "story"}}], post, "c1") == "story"
    assert delivery_post_type("instagram", None, post, "c1") == "reel"
    assert delivery_post_type("instagram", [], post, "other") == "post"
    assert delivery_post_type("facebook", None, SimpleNamespace(per_connection_settings={"c1": {"post_type": "bogus"}}), "c1") == "post"
    # One kind of post, or off the registry: nothing to say.
    # Unchosen, part 1's media decide: 2+ items are an Instagram carousel.
    two = [{"text": "", "media_ids": ["m1", "m2"]}]
    assert delivery_post_type("instagram", two, post, "other") == "carousel"
    assert delivery_post_type("instagram", two, post, "c1") == "reel"
    uploaded = SimpleNamespace(status="uploaded")
    media_post = SimpleNamespace(per_connection_settings={}, media=[uploaded, uploaded, SimpleNamespace(status="failed")])
    assert delivery_post_type("instagram", None, media_post, "c1") == "carousel"
    assert delivery_post_type("instagram", None, SimpleNamespace(per_connection_settings={}, media=[uploaded]), "c1") == "post"
    assert delivery_post_type("facebook", two, SimpleNamespace(per_connection_settings={}), "c1") == "post"
    assert delivery_post_type("x", None, post, "c1") is None
    assert delivery_post_type(None, None, None, "c1") is None


def test_the_catalog_says_what_an_unchosen_post_type_falls_to():
    """``auto_post_types``: the steps of ``effective_post_type`` with no choice,
    so the composer follows the media as the send does — Instagram's
    2+ items a carousel, every other network its one default."""
    admin = type("Admin", (), {"is_admin": True})()
    served = {n["platform"]: n["auto_post_types"] for n in networks_catalog(admin)["networks"]}
    assert served["instagram"] == [{"min_items": 0, "post_type": "post"}, {"min_items": 2, "post_type": "carousel"}]
    assert served["facebook"] == [{"min_items": 0, "post_type": "post"}]
    assert served["x"] == [{"min_items": 0, "post_type": "post"}]
    NetworksResponse.model_validate(networks_catalog(admin))
    for name, steps in served.items():
        provider = PROVIDERS[name]
        for count in range(provider.media.max_items_per_part + 2):
            step = [s for s in steps if s["min_items"] <= count][-1]
            assert step["post_type"] == provider.effective_post_type(None, count), (name, count)
