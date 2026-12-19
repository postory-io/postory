"""Pydantic edge of the posts domain — ``app.schemas.post`` (pure validation, no I/O).

The schemas here are load-bearing beyond simple coercion:

* ``validate_topic_tag`` / ``validate_community_id`` are the ONLY guard on values that become an
  X community id / topic tag at publish time; a '.' or '&' in a topic tag breaks the platform
  call, and blank must normalize to None (not the string "").
* ``connection_content_overrides`` is capped at 20 entries — the map is the per-account copy
  blob; an unbounded map is an unbounded JSONB write.
* ``PartInput`` must NOT share a mutable ``media_ids`` default across instances, or one part's
  media would leak onto another (the classic ``def f(x=[])`` bug in schema form).
* ``UpdatePostRequest`` is ``model_fields_set``-driven: the whole PUT per-connection-settings
  algorithm distinguishes "field omitted" from "field set to null". If a Pydantic upgrade ever
  changed that semantics it would silently rewrite users' account settings.
* ``PostStatus`` / ``UpdatePostStatusRequest`` pin the closed status set — ``session_shadow``
  and ``published`` are deliberately NOT client-settable statuses.
"""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from app.schemas.post import (
    CreatePostRequest,
    PartInput,
    PostResponse,
    PostStatus,
    UpdatePostRequest,
    UpdatePostStatusRequest,
)


# ─── topic_tag / community_id validators ─────────────────────────────────────


def test_topic_tag_blank_becomes_none():
    """A whitespace-only tag normalizes to None, never the string ''."""
    assert CreatePostRequest(content="x", topic_tag="  ").topic_tag is None


def test_topic_tag_too_long_rejected():
    """51 chars exceeds the 50-char cap."""
    with pytest.raises(ValidationError):
        CreatePostRequest(content="x", topic_tag="a" * 51)


def test_topic_tag_dot_rejected():
    """A '.' would break the platform community/topic call."""
    with pytest.raises(ValidationError, match="cannot contain"):
        CreatePostRequest(content="x", topic_tag="a.b")


def test_topic_tag_ampersand_rejected():
    """'&' is likewise forbidden."""
    with pytest.raises(ValidationError):
        CreatePostRequest(content="x", topic_tag="a&b")


def test_community_id_too_long_rejected():
    """Community id shares the 50-char cap."""
    with pytest.raises(ValidationError):
        CreatePostRequest(content="x", community_id="a" * 51)


def test_community_id_blank_becomes_none():
    """A whitespace-only community id normalizes to None."""
    assert CreatePostRequest(content="x", community_id="   ").community_id is None


# ─── connection_content_overrides cap ────────────────────────────────────────


def test_overrides_cap_rejects_21_entries():
    """The per-account override map is capped at 20 — an unbounded map is an unbounded write."""
    overrides = {uuid.uuid4(): "copy" for _ in range(21)}
    with pytest.raises(ValidationError):
        CreatePostRequest(content="x", connection_content_overrides=overrides)


def test_connection_platform_settings_validate_nested_values():
    """Per-account topics use the same platform-safe validation as the primary."""
    connection_id = uuid.uuid4()
    request = CreatePostRequest(
        content="x",
        connection_platform_settings={
            connection_id: {"topic_tag": "  AI  ", "is_ghost": False}
        },
    )
    assert request.connection_platform_settings[connection_id].topic_tag == "AI"

    with pytest.raises(ValidationError, match="cannot contain"):
        CreatePostRequest(
            content="x",
            connection_platform_settings={connection_id: {"topic_tag": "AI.News"}},
        )


# ─── PartInput ───────────────────────────────────────────────────────────────


def test_part_input_defaults():
    """An empty part is id=None, content='', media_ids=[]."""
    p = PartInput()
    assert p.id is None
    assert p.content == ""
    assert p.media_ids == []


def test_part_input_media_ids_not_shared_between_instances():
    """The mutable ``media_ids`` default must be per-instance — one part's media must not
    bleed onto another (the ``def f(x=[])`` trap in schema form)."""
    a = PartInput()
    b = PartInput()
    a.media_ids.append(uuid.uuid4())
    assert b.media_ids == []


# ─── UpdatePostRequest model_fields_set semantics ────────────────────────────


def test_update_fields_set_distinguishes_omitted_from_null():
    """The whole PUT algorithm rests on this — omitted != explicit null."""
    assert UpdatePostRequest().model_fields_set == set()
    assert UpdatePostRequest(topic_tag=None).model_fields_set == {"topic_tag"}


# ─── status enum ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("bad", ["session_shadow", "published", "ready_to_post"])
def test_update_status_rejects_non_client_statuses(bad):
    """session_shadow (chat scaffolding) and published are not client-settable statuses."""
    with pytest.raises(ValidationError):
        UpdatePostStatusRequest(status=bad)


def test_post_status_members_are_the_closed_set():
    """adding/removing a member is a schema break — pin the exact set."""
    assert {s.value for s in PostStatus} == {
        "draft",
        "scheduled",
        "archived",
    }


# ─── PostResponse round-trip ─────────────────────────────────────────────────


def test_post_response_thread_with_per_part_media_shape():
    """The nested ``segments[].media[]`` shape and field names are the FE contract."""
    now = "2026-07-15T10:30:00+00:00"
    seg_media = {
        "id": str(uuid.uuid4()),
        "public_url": "https://cdn/s.png",
        "media_type": "image",
        "mime_type": "image/png",
        "file_size": 12,
        "file_name": "s.png",
        "status": "uploaded",
        "position": 0,
    }
    resp = PostResponse.model_validate(
        {
            "id": str(uuid.uuid4()),
            "content": "part 1",
            "segments": [
                {"id": str(uuid.uuid4()), "content": "part 2", "media": [seg_media]}
            ],
            "is_thread": True,
            "status": "draft",
            "created_at": now,
            "updated_at": now,
            "event_date": now,
        }
    )
    dumped = resp.model_dump(mode="json")
    assert dumped["is_thread"] is True
    assert dumped["segments"][0]["content"] == "part 2"
    assert dumped["segments"][0]["media"][0]["public_url"] == "https://cdn/s.png"
    assert dumped["segments"][0]["media"][0]["media_type"] == "image"
    # per_connection_settings defaults to {} (never None) on the response.
    assert dumped["per_connection_settings"] == {}
