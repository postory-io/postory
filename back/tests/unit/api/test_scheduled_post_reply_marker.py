"""``_scheduled_post_to_response`` and the reply marker it now carries.

The calendar builds every post card from these rows (``lib/calendarTimelineItems``
on the FE), and a card offers *Publish now* inline. So a delivery whose post
answers a reply the user received on X has to say so on the wire, or the card
shows "Thanks! The scheduler does the heavy lifting" with nothing saying it answers
anyone.

Pure shaper, no session and no client: ``_scheduled_post_to_response`` reads its
inputs through ``getattr``/relationship attributes only, so a stand-in row is
enough — and that is the point of the two cases here. The ordinary row must
serialise **exactly** as it did before the field existed apart from the new null
key, which is what the second case pins.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from app.services.scheduled_posts_serialize import _scheduled_post_to_response

NOW = datetime(2026, 9, 19, 12, 0, tzinfo=timezone.utc)


def _post(**overrides) -> SimpleNamespace:
    fields = {
        "content": "Thanks! The scheduler does the heavy lifting.",
        "segments": [],
        "media": [],
        "per_connection_settings": {},
        "social_connection_id": None,
        "topic_tag": None,
        "community_id": None,
        "share_with_followers": True,
        "is_ghost": False,
        "reply_to_platform_post_id": None,
        "reply_to_author_username": None,
        "reply_to_text": None,
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


def _row(post: SimpleNamespace) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        post_id=uuid4(),
        social_connection_id=uuid4(),
        user_id=uuid4(),
        scheduled_at=NOW,
        status="pending",
        mode="auto",
        retry_count=0,
        failure_code=None,
        media_reason=None,
        published_at=None,
        platform_post_id=None,
        platform_post_url=None,
        next_retry_at=None,
        cancel_requested_at=None,
        platform_post_ids=[],
        published_part_count=0,
        created_at=NOW,
        updated_at=NOW,
        created_via="mcp",
        post=post,
        social_connection=None,
        # Not a frozen (approved) delivery — `_approved_delivery` returns None.
        resolved_parts=[],
        parts_confirmed_at=None,
        confirmed_settings=None,
    )


def test_reply_delivery_carries_its_target():
    out = _scheduled_post_to_response(
        _row(
            _post(
                reply_to_platform_post_id="1949000000000000001",
                reply_to_author_username="someone",
                reply_to_text="How are you getting that much reach without ads?",
            )
        )
    )

    assert out.reply_to is not None
    assert out.reply_to.id == "1949000000000000001"
    assert out.reply_to.author == "someone"
    assert out.reply_to.text == "How are you getting that much reach without ads?"
    # The permalink is the target's, not the post's — the card links to the
    # reply being answered.
    assert "1949000000000000001" in out.reply_to.url


def test_ordinary_delivery_is_unchanged_but_for_the_null_key():
    out = _scheduled_post_to_response(_row(_post()))

    assert out.reply_to is None
    assert out.model_dump()["reply_to"] is None
    assert out.post_content == "Thanks! The scheduler does the heavy lifting."
