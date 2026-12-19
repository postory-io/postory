"""A media refusal's hint follows what is wrong.

A file that itself breaks a network's limit (Threads' frame rate, a size, a
type) is answered "make a new file" (``media_file_unfit``): telling the caller
to free the part sent a REST script through eight useless calls on 12-01. A
full part keeps "free the part" (``media_free_part``). Every code a part
collector emits is in one of the two sets (``publish_media_networks``).
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.mcp.errors import McpFailure
from app.services.posts.media_url_rules import MediaTarget, _check_x_rule, _refuse_if_part_full
from app.services.publish_media_networks import FILE_ISSUE_CODES, SET_ISSUE_CODES

pytestmark = pytest.mark.unit

APP = Path(__file__).resolve().parents[3] / "app"
#: The part collectors' modules (each provider's ``part_media_issues``).
COLLECTORS = (
    "services/publish_media_networks.py", "services/publish_media_preflight.py", "services/publish_media_meta.py",
    "services/publish_media_gbp.py", "services/publish_media_pinterest.py", "services/publish_media_youtube.py",
    "services/mastodon/rules.py", "services/telegram_channels/rules.py", "services/networks/validation.py",
)
#: Codes on the part field that are no attach rule: text limits (``validation``)
#: and a removed file at publish (``publish_media_preflight``).
NOT_ATTACH = {"text_too_long", "too_many_links", "media_unavailable"}


def _video(seconds=360.0, size=85_000):
    return SimpleNamespace(media_type="video", mime_type="video/mp4", file_size=size, frame_rate=30.0,
                           width=320, height=180, duration_seconds=seconds)


def _refusal(*args, **kwargs) -> dict:
    with pytest.raises(McpFailure) as caught:
        _check_x_rule(*args, **kwargs)
    return caught.value.to_dict()


def test_every_collector_code_has_a_kind():
    pattern = re.compile(r'(?:Issue|issue_from_http|_issue)\(\s*field\s*,\s*"([a-z_]+)"')
    codes = {code for path in COLLECTORS for code in pattern.findall((APP / path).read_text())} - NOT_ATTACH
    assert codes, "the scan found no collector code"
    assert not FILE_ISSUE_CODES & SET_ISSUE_CODES
    assert codes <= FILE_ISSUE_CODES | SET_ISSUE_CODES, sorted(codes - FILE_ISSUE_CODES - SET_ISSUE_CODES)


def test_a_file_that_breaks_a_limit_is_told_to_make_a_new_file():
    body = _refusal([_video()], "", 1, platform="threads")
    assert body["message"] == "Threads accepts videos up to 5 minutes."
    assert body["hint_id"] == "media_file_unfit" and body["platform"] == "threads"
    assert "get_platform_rules" in body["hint"] and "remove_media" not in body["hint"]


def test_a_full_part_keeps_the_free_part_hint():
    assert _refusal([_video(30.0), _video(30.0)], "", 1, platform="x")["hint_id"] == "media_free_part"
    # A count issue beside a file issue: the part is full first.
    webp = SimpleNamespace(media_type="image", mime_type="image/webp", file_size=85_000)
    mixed = _refusal([_video(30.0)] * 20 + [webp], "", 1, platform="threads")
    assert {i["code"] for i in mixed["issues"]} == {"too_many_media", "unsupported_image_type"}
    assert mixed["hint_id"] == "media_free_part"
    with pytest.raises(McpFailure) as full:
        _refuse_if_part_full([_video(30.0)], "", 1, "x")
    assert full.value.fields["hint_id"] == "media_free_part"


def test_several_accounts_get_the_file_hint_only_for_a_file_issue():
    targets = [MediaTarget("x", "X"), MediaTarget("threads", "Threads")]
    body = _refusal([_video()], "", 1, platform=targets)
    assert body["hint_id"] == "media_multi_account_file" and "several parts" not in body["hint"]
    assert [a["platform"] for a in body["accounts_refusing"]] == ["threads"]
    assert _refusal([_video(30.0)] * 2, "", 1, platform=targets)["hint_id"] == "media_multi_account"


def test_a_video_over_one_accounts_cap_is_a_file_issue():
    from app.mcp.media_bodies import video_too_large
    from app.services.posts.media_video_caps import _too_large_for, _video_limit

    targets = [MediaTarget("x", "X"), MediaTarget("bluesky", "Bluesky")]
    seen = _video_limit("bluesky") + 1
    exc = _too_large_for(video_too_large(_video_limit(targets), seen), targets)
    assert exc.fields["hint_id"] == "media_multi_account_file"


POST = "8d6a2c1e-0000-4000-8000-000000000001"


def test_rest_names_routes_for_the_new_hints():
    from app.api.v1_rest_text import rest_text

    single = rest_text(_refusal([_video()], "", 1, platform="threads", post_id=POST))
    assert single["hint"].startswith("This file was not attached, and the same file is refused again")
    assert "GET /api/v1/platforms/threads/rules" in single["hint"]
    assert f"POST /api/v1/drafts/{POST}/media/from-url" in single["hint"] and "{" not in single["hint"]
    assert "get_platform_rules" not in single["hint"]
    targets = [MediaTarget("x", "X"), MediaTarget("threads", "Threads")]
    multi = rest_text(_refusal([_video()], "", 1, platform=targets, post_id=POST))
    assert f"PATCH /api/v1/drafts/{POST}" in multi["hint"] and "update_draft" not in multi["hint"]
    assert "{" not in multi["hint"]


@pytest.mark.parametrize("platform, hint_id", [("x", "media_free_part"), ("linkedin", "media_free_only_part")])
def test_rest_free_part_hints_name_the_draft(platform, hint_id):
    from app.api.v1_rest_text import rest_text

    body = rest_text(_refusal([_video(30.0)] * 2, "", 1, platform=platform, post_id=POST))
    assert body["hint_id"] == hint_id and body["post_id"] == POST and body["platform"] == platform
    assert f"GET /api/v1/drafts/{POST}" in body["hint"] and "{" not in body["hint"]
    # MCP keeps its tool's name.
    assert "remove_media" in _refusal([_video(30.0)] * 2, "", 1, platform=platform, post_id=POST)["hint"]
