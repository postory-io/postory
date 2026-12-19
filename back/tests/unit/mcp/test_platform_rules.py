"""``get_platform_rules``: one network's rules
from its provider, per account when one is named."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastmcp.exceptions import ToolError

from app.mcp import platform_rules_ops
from app.mcp import server  # noqa: F401  (registers every tool in the manifest)
from app.mcp.registry import TOOL_MANIFEST
from app.services.networks.base import CAP_STATES
from tests.factories import (
    make_bluesky_connection,
    make_threads_connection,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller


def _tool():
    return TOOL_MANIFEST["get_platform_rules"].fn


def _error(raised) -> dict:
    return json.loads(str(raised.value))


# --------------------------------------------------------------------------- #
# The ops, no database
# --------------------------------------------------------------------------- #
def test_x_without_an_account_names_both_tiers():
    out = platform_rules_ops.rules("x")
    assert out["text"]["limit"] == 280
    assert out["text"]["tiers"] == {"free": 280, "premium": 25000}
    assert "tier" not in out["text"] and "publish_limit" not in out["text"]
    assert out["text"]["counting"] == "x_weighted"
    # Since a link in the first X post is allowed, at the root-link surcharge.
    assert out["links"] == {"max_per_part": None, "allowed_in_first_part": True}
    assert out["media"]["max_images"] == 20 and out["media"]["max_videos"] == 1
    assert out["media"]["max_video_bytes"] == 512 * 1024 * 1024
    assert out["thread"] == {"state": "available", "max_parts": 25, "part_limit": 280}
    assert "account" not in out


@pytest.mark.parametrize(
    "account, tier, limit, publish",
    [
        (SimpleNamespace(verified_type=None, subscription_type="None"), "free", 280, 280),
        (SimpleNamespace(verified_type=None, subscription_type="Basic"), "premium", 25000, 25000),
        (SimpleNamespace(verified_type="blue", subscription_type=None), "premium", 25000, 25000),
        # Not read yet: write for 280, but publishing does not refuse past it.
        (SimpleNamespace(verified_type=None, subscription_type=None), "unknown", 280, 25000),
    ],
)
def test_x_tier_sets_the_limit(account, tier, limit, publish):
    text = platform_rules_ops._text(platform_rules_ops.get_provider("x"), account)
    assert (text["tier"], text["limit"], text["publish_limit"]) == (tier, limit, publish)


def test_threads_rules():
    out = platform_rules_ops.rules("threads")
    assert out["text"]["limit"] == 500 and out["text"]["unit"] == "characters"
    assert "tiers" not in out["text"]
    assert out["links"] == {"max_per_part": 5, "allowed_in_first_part": True}
    assert out["media"]["max_items_per_part"] == 20
    assert out["media"]["image_types"] == ["image/jpeg", "image/png"]
    assert out["media"]["max_video_seconds"] == 300
    assert out["capabilities"]["ghost"] == "available"
    assert out["capabilities"]["topic_tag"] == "available"


def test_threads_without_the_reply_permission_needs_a_reconnect_for_threads():
    account = SimpleNamespace(
        id="00000000-0000-0000-0000-000000000001", platform="threads",
        platform_username="me", platform_display_name=None, reply_permission=False,
    )
    out = platform_rules_ops.rules("threads", account)
    assert out["capabilities"]["thread"] == "needs_reconnect"
    assert out["thread"]["state"] == "needs_reconnect"


@pytest.mark.parametrize("server_limit", [2, 6])
def test_server_media_limit_reaches_account_rules_and_post_type(server_limit):
    account = SimpleNamespace(id="c1", platform="mastodon", platform_username="writer",
                              platform_auth_meta=json.dumps({"max_media_attachments": server_limit}))
    account_rules = platform_rules_ops.rules("mastodon", account)
    default_rules = platform_rules_ops.rules("mastodon")
    for rules, expected in [(account_rules, server_limit), (default_rules, 4)]:
        assert rules["media"]["max_items_per_part"] == rules["media"]["max_images"] == expected
        assert rules["media"]["max_videos"] == rules["media"]["max_gifs"] == 1
        assert rules["post_types"][0]["max_items"] == expected


def test_bluesky_rules():
    out = platform_rules_ops.rules("bluesky")
    assert out["text"]["limit"] == 300 and out["text"]["unit"] == "graphemes"
    assert out["media"]["max_video_bytes"] == 300_000_000
    assert out["media"]["mix_images_and_video"] is False
    assert "image/webp" in out["media"]["image_types"]


@pytest.mark.parametrize("platform", ["x", "threads", "bluesky", "linkedin"])
def test_every_capability_has_a_known_state(platform):
    caps = platform_rules_ops.rules(platform)["capabilities"]
    assert caps and set(caps.values()) <= set(CAP_STATES)


def test_settings_schema_is_the_providers_or_null(monkeypatch):
    provider = platform_rules_ops.get_provider("bluesky")
    if getattr(provider, "settings_schema", None) is None:
        assert platform_rules_ops.rules("bluesky")["settings_schema"] is None
    schema = {"type": "object", "properties": {}}
    monkeypatch.setattr(type(provider), "settings_schema", schema, raising=False)
    assert platform_rules_ops.rules("bluesky")["settings_schema"] == schema


# --------------------------------------------------------------------------- #
# The tool, through the wrapper
# --------------------------------------------------------------------------- #

@pytest.mark.db
async def test_unknown_platform_is_a_structured_refusal(db, fake_redis, monkeypatch):
    as_caller(monkeypatch, db, make_user(db))
    with pytest.raises(ToolError) as raised:
        await _tool()(platform="myspace")
    body = _error(raised)
    assert body["code"] == "invalid_argument"
    assert body["platforms"] == list(platform_rules_ops.publish_platforms())  # the registry's public networks
    assert {"x", "mastodon", "telegram"} <= set(body["platforms"])
    assert "pinterest" in body["platforms"]  # public
    assert "google_business" not in body["platforms"]  # preview: not a basic user's


def test_linkedin_personal_rules_one_post_up_to_20_images_or_one_video():
    # LinkedIn Personal is re-enabled: one post, 3,000
    # characters, no thread, delete available. Media
    # (multiImage): up to 20 images or one video, never mixed, no GIFs.
    out = platform_rules_ops.rules("linkedin")
    assert out["label"] == "LinkedIn Personal"
    assert out["text"]["limit"] == 3000 and out["text"]["counting"] == "utf16"
    assert out["thread"] == {"state": "unsupported", "max_parts": 1, "part_limit": 3000}
    assert (out["media"]["max_items_per_part"], out["media"]["max_images"],
            out["media"]["max_videos"], out["media"]["max_gifs"]) == (20, 20, 1, 0)
    assert out["capabilities"]["delete"] == "available"
    assert out["capabilities"]["first_comment"] != "available"


@pytest.mark.db
async def test_x_free_and_premium_basic_accounts(db, fake_redis, monkeypatch):
    user = make_user(db)
    free = make_x_connection(db, user, platform_user_id="1", platform_username="free_one",
                             subscription_type="None")
    paid = make_x_connection(db, user, platform_user_id="2", platform_username="paid_one",
                             subscription_type="Basic")
    as_caller(monkeypatch, db, user)

    out = await _tool()(platform="x", connection_id=str(free.id))
    assert (out["text"]["tier"], out["text"]["limit"], out["text"]["publish_limit"]) == ("free", 280, 280)
    assert out["account"]["label"] == "@free_one · X"

    out = await _tool()(platform="X", connection_id=str(paid.id))
    assert (out["text"]["tier"], out["text"]["limit"]) == ("premium", 25000)
    assert out["thread"]["part_limit"] == 25000


@pytest.mark.db
async def test_no_account_needed_without_connection_id(db, fake_redis, monkeypatch):
    as_caller(monkeypatch, db, make_user(db))
    out = await _tool()(platform="bluesky")
    assert out["text"]["limit"] == 300


@pytest.mark.db
async def test_an_account_on_another_platform_is_refused(db, fake_redis, monkeypatch):
    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1", platform_username="x_one")
    threads = make_threads_connection(db, user, platform_user_id="t", platform_username="t_one")
    bsky = make_bluesky_connection(db, user, platform_user_id="did:plc:b",
                                   platform_username="b.bsky.social")
    as_caller(monkeypatch, db, user)

    out = await _tool()(platform="threads", connection_id=str(threads.id))
    assert out["account"]["platform"] == "threads"
    with pytest.raises(ToolError) as raised:
        await _tool()(platform="x", connection_id=str(bsky.id))
    body = _error(raised)
    assert (body["code"], body["account_platform"]) == ("invalid_argument", "bluesky")


def test_a_one_video_networks_media_summary_is_no_carousel():
    """YouTube's second item is the video's cover."""
    from app.mcp.networks import media_summary

    assert media_summary("youtube") == (
        "per post 1 video, with an optional cover image; images JPEG or PNG up to 8 MB, videos up to 4 GB")
    assert "carousel" in media_summary("threads")
