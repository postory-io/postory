"""The chat agent's per-turn facts say which board post carries each live chat photo or video.

"What is video 2 and is it on post 1?" was answered "not attached" with no tool call, though post 1 carried it:
nothing in the facts said where a chat photo sat. Pinned: ``post_media.placement_line`` from this turn's read
(the items' ``chat_ids``, never words), nothing when the read failed or the board is empty; ``agent_source``
reads the media only with live photos and board posts; ``_label`` names a chat video as the chat does.
No model is called.
"""

from __future__ import annotations

import pytest

from app.agents.graph.agent_v2 import nodes as v2_nodes
from app.agents.graph.agent_v2.prompt import source_facts
from app.agents.graph.pipeline import post_media
from tests.support.fakes.graph import FakeCtx

pytestmark = pytest.mark.unit

PHOTO = {"id": "ph1", "n": 1, "r2_key": "k1", "mime": "image/jpeg", "url": "https://cdn/1.jpg"}
VIDEO = {"id": "v2", "n": 2, "r2_key": "k2", "mime": "video/mp4", "url": "https://cdn/2.mp4"}
SPARE = {"id": "ph3", "n": 3, "r2_key": "k3", "mime": "image/png", "url": "https://cdn/3.png"}


def _item(chat_id=None, kind="image", part=1, chat_ids=None):
    return {"id": f"m-{chat_id}-{part}", "type": kind, "url": "https://cdn/m", "chat_id": chat_id,
            "chat_ids": chat_ids if chat_ids is not None else ([chat_id] if chat_id else []), "prompt": None,
            "part": part}


def _state(media=None, posts=("a", "b"), photos=(PHOTO, VIDEO, SPARE), **extra):
    state = {"_user_id": "u1", "posts": [{"id": p, "post": f"text {p}"} for p in posts],
             "chat_photos": [dict(p) for p in photos], **extra}
    if media is not None:
        state[post_media.POST_MEDIA_KEY] = media
    return state


def test_each_photo_and_video_names_its_post_and_one_on_none_says_so():
    state = _state({"a": [_item("v2", "video"), _item()], "b": [_item("ph1"), _item("ph1", part=3)]})
    line = post_media.placement_line(state)
    assert line == ("## Chat photos on the posts (read this turn)\n"
                    "photo 1: on post [2], post [2] part 3; video 2: on post [1]; photo 3: on no post")


def test_a_photo_on_two_posts_names_both_and_a_removed_one_is_not_listed():
    state = _state({"a": [_item("ph1")], "b": [_item("ph1")]}, chat_photos_removed=["ph3"])
    assert post_media.placement_line(state).endswith("photo 1: on post [1], post [2]; video 2: on no post")


def test_no_board_posts_or_no_live_photos_give_no_line():
    assert post_media.placement_line(_state({}, posts=())) == ""
    assert post_media.placement_line(_state({"a": []}, photos=())) == ""


async def test_a_failed_read_claims_no_placement_and_a_later_full_read_clears_it(monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(post_media, "read", broken)
    state = _state()
    await post_media.load(state)
    assert state[post_media.READ_FAILED_KEY] is True
    assert post_media.placement_line(state) == ""  # never "on no post" from a failed read

    monkeypatch.setattr(post_media, "read", lambda *a: {"c": [_item("ph1")]})
    await post_media.load(state, [{"id": "c"}])  # a create's part read: the failure before it still stands
    assert post_media.placement_line(state) == ""

    monkeypatch.setattr(post_media, "read", lambda *a: {"a": [_item("ph1")], "b": []})
    await post_media.load(state)
    assert state[post_media.READ_FAILED_KEY] is False
    assert "photo 1: on post [1]" in post_media.placement_line(state)


def test_a_chat_video_on_a_post_is_named_chat_video():
    state = _state({"a": [_item("v2", "video"), _item("ph1")]})
    labels = [label for _item_, label in post_media.labelled(state, "a")]
    assert labels == ["video, chat video 2", "image, chat photo 1"]


async def test_the_source_node_reads_media_only_with_live_photos_and_board_posts(monkeypatch):
    calls = []

    async def fake_load(state, posts=None):
        calls.append(posts)
        state[post_media.POST_MEDIA_KEY] = {"a": [_item("v2", "video")]}
        state[post_media.READ_FAILED_KEY] = False
        return state[post_media.POST_MEDIA_KEY]

    monkeypatch.setattr(post_media, "load", fake_load)
    assert await v2_nodes.read_post_media(_state(photos=())) is False
    assert await v2_nodes.read_post_media(_state(posts=())) is False
    assert calls == []
    state = _state()
    assert await v2_nodes.read_post_media(state) is True and calls == [None]


def test_the_chat_agent_facts_carry_the_line_only_after_this_turns_read():
    media = {"a": [_item("v2", "video")], "b": []}
    read = FakeCtx(_state(media, **{v2_nodes.POST_MEDIA_READ_KEY: True}))
    assert "photo 1: on no post; video 2: on post [1]; photo 3: on no post" in source_facts(read)
    stale = FakeCtx(_state(media, **{v2_nodes.POST_MEDIA_READ_KEY: False}))
    assert "Chat photos on the posts" not in source_facts(stale)
