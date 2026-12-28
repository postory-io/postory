"""The network registry holds every network number the old constants held."""

from __future__ import annotations

import pytest

from app.services import post_length
from app.services.networks.registry import describe, get_provider
from app.services.networks.base import UnsupportedPlatform

X, THREADS, BLUESKY = (get_provider(p) for p in ("x", "threads", "bluesky"))


def test_text_limits_and_the_names_that_stay():
    """The registry owns the numbers; the names importers use read them.

    The old copies in threads_util, post_delivery_validation and bluesky.publish
    were held equal here (step 1) before they were deleted."""
    from app.services import post_delivery_validation as pdv

    assert (X.text.limit, X.text.premium_limit) == (280, 25000)
    assert (THREADS.text.limit, THREADS.text.max_links) == (500, 5)
    assert BLUESKY.text.limit == 300
    assert get_provider("linkedin").text.limit == 3000
    assert (post_length.X_FREE_LIMIT, post_length.X_PREMIUM_LIMIT) == (280, 25000)
    assert (post_length.THREADS_LIMIT, post_length.BLUESKY_LIMIT, post_length.LINKEDIN_LIMIT) == (500, 300, 3000)
    assert pdv.THREADS_MAX_LINKS == 5
    assert (X.text.counting, THREADS.text.counting, BLUESKY.text.counting) == (
        "x_weighted", "code_points", "graphemes")


def test_media_rules_equal_the_preflight_and_card():
    """``publish_media_preflight`` reads Threads', X's and Bluesky's numbers from
    their providers; the official numbers are pinned here."""
    from app.services import publish_media_networks as networks_pre
    from app.services import publish_media_preflight as pre
    from app.services.bluesky import publish as bsky
    from app.mcp.media_chat_ops import _platform_rules

    assert THREADS.media.max_items_per_part == pre.THREADS_MAX_MEDIA
    assert THREADS.media.image_mimes == pre.THREADS_IMAGE_MIMES
    assert THREADS.media.max_image_bytes == pre.THREADS_MAX_IMAGE_BYTES
    assert THREADS.media.max_video_bytes == pre.THREADS_MAX_VIDEO_BYTES
    assert THREADS.media.max_video_seconds == pre.THREADS_MAX_VIDEO_SECONDS
    assert (X.media.max_images, X.media.max_gifs, X.media.max_videos) == (20, 1, 1)
    assert (bsky.MAX_IMAGES, bsky.MAX_VIDEO_BYTES) == (4, 300_000_000) == (
        BLUESKY.media.max_images, BLUESKY.media.max_video_bytes)
    assert BLUESKY.media.max_video_seconds == 600
    assert networks_pre.MAX_VIDEO_BYTES == BLUESKY.media.max_video_bytes
    linkedin = get_provider("linkedin").media
    assert (linkedin.max_items_per_part, linkedin.max_images, linkedin.max_videos) == (20, 20, 1)
    assert not linkedin.mix_images_and_video
    assert linkedin.image_mimes == frozenset({"image/jpeg", "image/png", "image/gif"})
    # Built now: a preview test may have imported the module under its own patched registry.
    assert _platform_rules() == {
        "x": "X: up to 20 images, or 1 GIF, or 1 video per part.",
        "threads": "Threads: up to 20 items per part; images JPEG or PNG only.",
        "bluesky": "Bluesky: up to 4 images or 1 video per part.",
        "linkedin": "LinkedIn: up to 20 images or one video per post, not mixed.",
        "instagram": "Instagram: at least one image or video; up to 20 in a carousel; a reel is one video.",
        "facebook": "Facebook: up to 10 photos or one video per post, not mixed; a reel is one video.",
        "tiktok": "TikTok: one video, or 1–35 JPEG, PNG or WebP photos.",
        "youtube": "YouTube: one video; for a cover, set thumbnail_media_id to a JPEG "
                   "or PNG library file's id.",
        "pinterest": "Pinterest: 1–5 images or one video per Pin, not mixed.",
        "mastodon": "Mastodon: up to 4 images, or one video, GIF or audio file, per part.",
        "telegram": "Telegram: up to 10 photos and videos per post, or one GIF or one MP3 or M4A audio file alone.",
        "discord": "Discord: up to 10 images, GIFs and videos per message, 20 MB each and 24 MB together.",
    }


TIERS = [
    (None, None), ("none", None), ("none", "None"), ("none", "Basic"), ("blue", None),
    ("blue", "None"), ("business", None), ("government", "none"), (None, "PremiumPlus"),
    ("none", "premium"), ("", ""),
]


@pytest.mark.parametrize("verified, subscription", TIERS)
@pytest.mark.parametrize("platform", ["x", "threads", "bluesky", "linkedin"])
def test_per_account_limits_equal_post_length(platform, verified, subscription):
    account = {"verified_type": verified, "subscription_type": subscription}
    rules = get_provider(platform).text
    assert rules.advise_limit(account) == post_length.account_limit(platform, verified, subscription)
    assert rules.publish_limit(account) == post_length.publish_limit(platform, verified, subscription)


def test_premium_basic_writes_long_and_free_x_writes_280():
    assert X.text.advise_limit({"verified_type": "none", "subscription_type": "Basic"}) == 25000
    assert X.text.advise_limit({"verified_type": "none", "subscription_type": "None"}) == 280


def test_lookup():
    assert get_provider("x") is X
    assert not get_provider("linkedin").paused  # LinkedIn Personal publishes
    assert get_provider("tiktok").release == "public"  # TikTok approved the app
    assert get_provider("youtube").release == "public"  # Google verified its scopes
    assert get_provider("pinterest").release == "public"  # Pinterest granted Standard access
    assert get_provider("instagram").release == get_provider("facebook").release == "public"  # Meta approved
    with pytest.raises(UnsupportedPlatform, match="Unsupported publish platform: unknown"):
        get_provider("unknown")
    assert isinstance(UnsupportedPlatform("x"), ValueError)


def test_capability_states():
    from types import SimpleNamespace

    assert THREADS.capability_state(SimpleNamespace(reply_permission=False), "thread") == "needs_reconnect"
    assert THREADS.capability_state(SimpleNamespace(reply_permission=True), "thread") == "available"
    assert get_provider("linkedin").capability_state(None, "thread") == "unsupported"
    assert X.capability_state(None, "delete") == "available"
    assert THREADS.capability_state(None, "delete") == "available"
    # Connected before the connect asked for threads_delete: reconnect, whoever owns it.
    assert THREADS.capability_state(SimpleNamespace(granted_scopes=None), "delete") == "needs_reconnect"
    assert THREADS.capability_state(SimpleNamespace(granted_scopes="threads_basic threads_delete"), "delete") == "available"
    assert get_provider("linkedin").capability_state(None, "delete") == "available"
    # The delivery plan (post_plan) sends waits, the finisher and the first
    # comment on every chain network; on Threads they are replies too.
    for provider in (X, get_provider("bluesky"), THREADS):
        for name in ("first_comment", "part_delay", "finisher"):
            assert provider.capability_state(None, name) == "available", (provider.platform, name)
    for name in ("first_comment", "part_delay", "finisher"):
        assert THREADS.capability_state(SimpleNamespace(reply_permission=False), name) == "needs_reconnect"
    # LinkedIn's API has no comments: nothing about them is "coming".
    for name in ("first_comment", "finisher", "part_delay", "reply_control", "replies"):
        assert get_provider("linkedin").capability_state(None, name) == "unsupported", name
    # A new capability is off everywhere until a network turns it on.
    for provider in (X, THREADS, get_provider("bluesky"), get_provider("linkedin")):
        assert provider.capability_state(None, "edit_published") == "unsupported"
    with pytest.raises(KeyError):
        X.capability_state(None, "teleport")


async def test_unbuilt_operations_are_declared_unsupported():
    from app.services.networks.base import UnsupportedCapability

    # Threads' and LinkedIn's deletes are built (Threads admins only until Meta's
    # review); LinkedIn reads nothing, so no mention search.
    with pytest.raises(UnsupportedCapability):
        await get_provider("linkedin").search_mentions(None, None, "ab", 5)
    with pytest.raises(UnsupportedCapability):
        await THREADS.search_mentions(None, None, "ab", 5)  # no public search


def test_describe_is_plain_data():
    import json

    out = describe("threads")
    json.dumps(out)
    assert out["limits"] == {"base": 500, "premium": None, "links": 5, "hashtags": None}
    assert out["capabilities"]["ghost"] == "available"


def test_official_video_limits_2026_11_22():
    """Each network's video and photo caps, as its own docs state them (read 2026-11-22):
    the LinkedIn Videos API, the Facebook Reels API and Page photos, TikTok's media
    transfer guide."""
    from app.services.networks.base import GB, MB, duration_label, size_label

    linkedin, facebook, tiktok = (get_provider(p) for p in ("linkedin", "facebook", "tiktok"))
    assert (linkedin.media.max_video_bytes, linkedin.media.max_video_seconds) == (500 * MB, 30 * 60)
    assert facebook.media.max_image_bytes == 10 * MB
    reel = next(t for t in facebook.post_types() if t.id == "reel")
    assert reel.max_video_seconds == 90
    assert (tiktok.media.max_video_bytes, tiktok.media.max_video_seconds) == (4 * GB, 600)
    assert [size_label(n) for n in (300_000_000, 4 * GB, int(1.55 * GB), 8 * MB)] == [
        "286 MB", "4 GB", "1.5 GB", "8 MB"]
    assert [duration_label(s) for s in (90, 300, 600, 14400, 1)] == [
        "90 seconds", "5 minutes", "10 minutes", "4 hours", "1 second"]
