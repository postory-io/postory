"""One text-limit model for an account across the API and MCP.

The newcomer walk found `GET /api/v1/accounts` saying `text_max: 25000` for an
X account whose tier was unread while `POST /api/v1/posts` judged the same
307-character post against `limit: 280`. Now `text_max` and every part's
`limit` are what the network accepts from the account (``publish_limit``, what
publish refuses past), and the limit to write for rides beside it where it is
lower: `text_advice` on the account, `advice`/`over_advice` on a part.
"""

import json
from types import SimpleNamespace

import pytest

from app.mcp.drafts_ops import _part_lengths
from app.mcp.tools_accounts import _limits

UNREAD = SimpleNamespace(platform="x", verified_type=None, subscription_type=None)
FREE = SimpleNamespace(platform="x", verified_type=None, subscription_type="None")
PREMIUM = SimpleNamespace(platform="x", verified_type=None, subscription_type="Basic")
TEXT_307 = "a" * 307


def test_unread_x_account_accepts_premium_and_advises_free():
    limits = _limits(UNREAD)
    assert (limits["text_max"], limits["text_advice"]) == (25000, 280)

    [part] = _part_lengths(UNREAD, [TEXT_307])
    assert part["limit"] == limits["text_max"]
    assert (part["chars"], part["fits"], part["advice"], part["over_advice"]) == (307, True, 280, True)
    assert "over_by" not in part  # fits: no repair facts against the accepted limit


def test_unread_x_part_under_the_advice_is_not_over_it():
    [part] = _part_lengths(UNREAD, ["a" * 200])
    assert (part["fits"], part["advice"], part["over_advice"]) == (True, 280, False)


@pytest.mark.parametrize("conn,limit", [(FREE, 280), (PREMIUM, 25000)])
def test_known_tier_has_one_limit_and_no_advice(conn, limit):
    limits = _limits(conn)
    assert limits["text_max"] == limit and "text_advice" not in limits

    [part] = _part_lengths(conn, [TEXT_307])
    assert part["limit"] == limit
    assert part["fits"] is (307 <= limit)
    assert "advice" not in part and "over_advice" not in part


def test_known_free_x_part_over_280_does_not_fit_and_carries_repairs():
    [part] = _part_lengths(FREE, [TEXT_307])
    assert (part["fits"], part["over_by"]) == (False, 27)
    assert "clean_cut" in part


@pytest.mark.parametrize("platform,limit", [("threads", 500), ("bluesky", 300)])
def test_other_networks_have_no_advice(platform, limit):
    conn = SimpleNamespace(platform=platform, verified_type=None, subscription_type=None,
                           reply_permission=True, token_status="valid")
    [part] = _part_lengths(conn, ["a" * 310])
    assert part["limit"] == limit and "advice" not in part


def test_a_multi_account_drafts_entry_keeps_the_advice():
    from app.mcp.draft_accounts import _fit

    [part] = _part_lengths(UNREAD, [TEXT_307])
    assert _fit(part) == {"chars": 307, "limit": 25000, "fits": True, "advice": 280, "over_advice": True}


@pytest.mark.parametrize("cap", [2, 6])
def test_account_and_upload_card_report_server_attachment_limits(cap):
    from app.mcp.media_chat_ops import target_rule_lines
    from app.services.posts.media_url_rules import MediaTarget

    connection = SimpleNamespace(platform="mastodon", platform_auth_meta=json.dumps({"max_media_attachments": cap}))
    target = MediaTarget("mastodon", "server", cap)
    assert f"{cap} images" in _limits(connection)["media"]
    assert f"{cap} images" in target_rule_lines([target])[0]
    assert "2 images" in target_rule_lines([target, MediaTarget("mastodon", "smaller", 2)])[0]
