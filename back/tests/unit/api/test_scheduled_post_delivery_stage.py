"""``_scheduled_post_to_response`` carries ``delivery_stage``.

A scheduled delivery on an async network (YouTube, TikTok) stays ``publishing``
over many worker runs; the calendar row says what it waits on, as Publish now's
status read does (``publish/views.tasks_status``): the stage of the provider's
checkpoint in ``confirmed_settings`` (``async_delivery.stage``), only while the
row is ``publishing`` with nothing out yet. Every other row carries null.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.services.scheduled_posts_serialize import _scheduled_post_to_response

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc)


def _row(status: str, confirmed_settings: dict | None, published_part_count: int = 0) -> SimpleNamespace:
    post = SimpleNamespace(
        content="A video", segments=[], media=[], per_connection_settings={},
        social_connection_id=None, topic_tag=None, community_id=None,
        share_with_followers=True, is_ghost=False, reply_to_platform_post_id=None,
        reply_to_author_username=None, reply_to_text=None,
    )
    return SimpleNamespace(
        id=uuid4(), post_id=uuid4(), social_connection_id=uuid4(), user_id=uuid4(),
        scheduled_at=NOW, status=status, mode="auto", retry_count=0, failure_code=None,
        media_reason=None, published_at=None, platform_post_id=None, platform_post_url=None,
        next_retry_at=None, cancel_requested_at=None, platform_post_ids=[],
        published_part_count=published_part_count, created_at=NOW, updated_at=NOW,
        created_via="web", post=post, social_connection=None, resolved_parts=[],
        parts_confirmed_at=None, confirmed_settings=confirmed_settings,
    )


LATER = time.time() + 3600


@pytest.mark.parametrize("checkpoint, stage", [
    ({"phase": "uploading", "session_uri": "https://upload"}, "uploading"),
    ({"phase": "processing", "video_id": "abc"}, "processing"),
    ({"phase": "waiting", "wait": "daily_limit", "wait_until": LATER}, "daily_limit"),
    ({"phase": "waiting", "wait": "account_limit", "wait_until": LATER}, "account_limit"),
])
def test_publishing_youtube_row_carries_its_stage(checkpoint, stage):
    out = _scheduled_post_to_response(_row("publishing", {"youtube_state": checkpoint}))
    assert out.delivery_stage == stage


def test_publishing_tiktok_row_carries_its_stage():
    out = _scheduled_post_to_response(_row("publishing", {"tiktok_state": {"phase": "processing", "publish_id": "p1"}}))
    assert out.delivery_stage == "processing"


@pytest.mark.parametrize("status, settings, parts", [
    ("publishing", None, 0),                                                  # not an async network
    ("publishing", {"youtube_state": {"phase": "uploading"}}, 1),             # a part is out
    ("published", {"youtube_state": {"phase": "complete", "video_id": "v"}}, 1),
    ("failed", {"youtube_state": {"phase": "uploading"}}, 0),                 # not in flight
    ("pending", None, 0),
])
def test_other_rows_carry_none(status, settings, parts):
    out = _scheduled_post_to_response(_row(status, settings, parts))
    assert out.delivery_stage is None
