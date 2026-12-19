"""The three cases a review of the channel provider contract found:
a paused account's media cap in a draft with several accounts, a paused network
refused before any credential call, a full mixed-media album reported as full."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from app.mcp.errors import McpFailure
from app.services.chat_attachments.attach import NOT_ALLOWED, POST_FULL, room_refusal
from app.services.coded_http_error import CodedHTTPException
from app.services.networks.registry import PROVIDERS, acting_for
from app.services.posts.media_url_rules import _Candidate, _check_x_rule, rule_targets


def _account(owner, platform, handle, **kw):
    kw.setdefault("platform_auth_meta", None)
    return SimpleNamespace(id=uuid4(), user_id=owner, platform=platform, platform_username=handle, **kw)


# --- 1. A paused account's cap in a draft with several accounts -------------------


def test_a_paused_account_beside_another_still_caps_the_shared_media(monkeypatch, meta_preview):
    from app.services.chat_attachments.attach import post_media_limit

    owner = uuid4()
    threads = _account(owner, "threads", "writer")
    paused = _account(owner, "mastodon", "small", platform_auth_meta=json.dumps({"max_media_attachments": 2}))
    hidden = _account(owner, "instagram", "preview")  # a preview network this user may not see
    monkeypatch.setattr("app.services.x_import_mcp.owned_connections", lambda db, user_id: [threads, paused, hidden])
    monkeypatch.setattr(PROVIDERS["mastodon"], "paused", True)
    post = SimpleNamespace(
        user_id=owner, social_connection_id=threads.id,
        per_connection_settings={str(paused.id): {"target": True}, str(hidden.id): {"target": True}},
    )

    with acting_for(None):
        targets = rule_targets(MagicMock(), post)
        assert post_media_limit(MagicMock(), post, "mastodon") == 2

    assert [(t.platform, t.max_items) for t in targets] == [("threads", 20), ("mastodon", 2)]
    _check_x_rule([_Candidate()] * 2, "", 1, targets)
    with pytest.raises(McpFailure) as caught:
        _check_x_rule([_Candidate()] * 3, "", 1, targets)
    assert [a["platform"] for a in caught.value.fields["accounts_refusing"]] == ["mastodon"]


# --- 2. A paused network refused before any credential call -----------------------


def test_mcp_names_the_pause_of_a_paused_account_on_a_publishing_call(monkeypatch):
    from app.mcp import accounts

    owner = uuid4()
    paused = _account(owner, "mastodon", "small")
    monkeypatch.setattr(PROVIDERS["mastodon"], "paused", True)
    monkeypatch.setattr(accounts, "owned_connections", lambda db, user_id: [paused])
    caller = SimpleNamespace(user_id=owner)

    with acting_for(None), pytest.raises(McpFailure) as caught:
        accounts._one_of(MagicMock(), caller, [], paused.id, accounts.publish_platforms())
    assert caught.value.code == "network_paused"
    assert caught.value.fields["platform"] == "mastodon"

    from app.api.v1_invoke import status_for
    assert status_for(caught.value, "network_paused") == 409


def test_tiktok_confirm_on_a_paused_network_makes_no_creator_lookup(monkeypatch):
    from app.api.routes import posts_tiktok

    monkeypatch.setattr(PROVIDERS["tiktok"], "paused", True)
    monkeypatch.setattr(posts_tiktok, "account", lambda db, user, account_id: SimpleNamespace(platform="tiktok"))
    monkeypatch.setattr(posts_tiktok, "schedule_for_idempotency_key", lambda *args: None)

    async def lookup(*args):
        raise AssertionError("a creator lookup (a token call) on a paused network")

    monkeypatch.setattr(posts_tiktok, "creator_info", lookup)
    body = SimpleNamespace(idempotency_key=None, options=SimpleNamespace(post_mode="DIRECT_POST"))

    with pytest.raises(CodedHTTPException) as caught:
        asyncio.run(posts_tiktok.confirm(uuid4(), uuid4(), body, SimpleNamespace(id=uuid4()), None))
    assert (caught.value.status_code, caught.value.code) == (409, "network_paused")


# --- 3. A full mixed-media album is full -----------------------------------------


def _image():
    return _Candidate("image", "image/jpeg")


def _video():
    return _Candidate("video", "video/mp4")


@pytest.mark.parametrize("platform, held, candidate", [
    ("instagram", [_image()] * 10 + [_video()] * 10, _image()),
    ("instagram", [_image()] * 20, _video()),
    ("threads", [_video()] * 19 + [_image()], _video()),
    ("telegram", [_image()] * 5 + [_video()] * 5, _image()),
])
def test_a_mixed_album_at_its_item_limit_is_full(platform, held, candidate):
    limit = PROVIDERS[platform].media.max_items_per_part
    refusal = room_refusal(platform, held, candidate)
    assert refusal.code == POST_FULL
    assert refusal.fields["limit"] == limit
    assert refusal.message.endswith(f"takes {limit} items per post, and this post already has {limit}.")


def test_a_mixed_album_with_room_takes_one_more():
    assert room_refusal("instagram", [_image()] * 9 + [_video()] * 10, _image()) is None


@pytest.mark.parametrize("platform, held, candidate", [
    ("x", [_image()] * 4, _video()),  # X's video goes alone, full or not
    ("x", [_video()], _image()),
    ("bluesky", [_image()] * 4, _video()),
])
def test_where_the_mix_itself_is_refused_the_media_rule_answers(platform, held, candidate):
    assert room_refusal(platform, held, candidate).code == NOT_ALLOWED


def test_photos_only_keep_their_photo_wording():
    refusal = room_refusal("x", [_image()] * 20, _image())
    assert (refusal.code, refusal.message) == (POST_FULL, "X takes 20 photos per post, and this post already has 20.")
