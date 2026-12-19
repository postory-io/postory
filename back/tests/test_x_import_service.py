"""What the archive keeps, and the façade the MCP server still reads it through.

The admin-import walk this file used to drive is gone (``x_data.execute`` owns
the walk now, and ``tests/test_x_data_walk.py`` drives it). What survived is the
classification — inverted, so it is pinned here in its new form:
the archive KEEPS nested replies, self-thread continuations, stub parents and
empty text, and records why, because a row without a vector is still a row.
"""

from __future__ import annotations

import uuid

from app.models.x_import import XImportedPost, XImportedReply
from app.services import x_import_service as facade
from app.services.x_data import classify
from tests.factories import make_user, make_x_connection


def _tweet(tweet_id: str, text: str = "an original post", **kw) -> dict:
    base = {
        "id": tweet_id,
        "text": text,
        "timestamp": "2026-08-01T12:00:00+00:00",
        "likes": 3, "reposts": 1, "replies": 2, "quotes": 0, "views": 100,
        "media_type": "TEXT", "media_urls": [], "video_urls": [],
        "is_repost": False, "is_quote_post": False,
        "in_reply_to_id": None, "is_thread_reply": False,
        "permalink": f"https://x.com/i/web/status/{tweet_id}",
        "author_username": "me_user", "author_display_name": "Me",
    }
    base.update(kw)
    return base


def _parent(parent_id: str = "p1", text: str = "the parent post", **kw) -> dict:
    p = _tweet(parent_id, text, author_username="other_person", author_display_name="Other")
    p.update(kw)
    return p


def _reply(reply_id: str, text: str = "my reply", parent: dict | None = None, **kw) -> dict:
    r = _tweet(reply_id, text)
    r["is_reply"] = True
    r["parent"] = parent
    r.update(kw)
    return r


# --------------------------------------------------------------------------- #
# Posts
# --------------------------------------------------------------------------- #
class TestClassifyPost:
    def test_keep(self):
        assert classify.classify_post(_tweet("t1")) == classify.KEEP

    def test_quote_post_kept(self):
        assert classify.classify_post(_tweet("t1", is_quote_post=True)) == classify.KEEP

    def test_repost_skipped(self):
        assert classify.classify_post(_tweet("t1", is_repost=True)) == classify.SKIP_REPOST

    def test_media_only_post_is_kept_without_text(self):
        post = _tweet("t1", "   ", media_type="IMAGE")
        assert classify.classify_post(post) == classify.KEEP
        assert classify.content_fields(post)["text"] is None

    def test_reply_defensively_dropped(self):
        assert classify.classify_post(_tweet("t1", is_reply=True)) == classify.SKIP_IS_REPLY

    def test_no_id_is_not_storable(self):
        assert classify.classify_post(_tweet("")) == classify.SKIP_NO_ID


# --------------------------------------------------------------------------- #
# Replies — everything is kept; the flags say what it is
# --------------------------------------------------------------------------- #
class TestClassifyReply:
    def test_plain_reply_is_neither_nested_nor_self_thread(self):
        reply = _reply("r1", parent=_parent())
        assert classify.classify_reply(reply) == classify.KEEP
        assert classify.reply_flags(reply, "me_user") == (False, False)

    def test_reply_to_a_reply_is_kept_and_flagged_nested(self):
        reply = _reply("r1", parent=_parent(in_reply_to_id="p0"))
        assert classify.classify_reply(reply) == classify.KEEP
        assert classify.reply_flags(reply, "me_user")[0] is True

    def test_conversation_mismatch_is_nested(self):
        reply = _reply("r1", parent=_parent("p1"), conversation_id="c9")
        assert classify.reply_flags(reply, "me_user")[0] is True

    def test_self_thread_is_kept_and_flagged_case_insensitively(self):
        reply = _reply("r1", parent=_parent(author_username="ME_USER"))
        assert classify.classify_reply(reply) == classify.KEEP
        assert classify.reply_flags(reply, "me_user")[1] is True

    def test_stub_parent_is_kept_with_no_parent_text(self):
        reply = _reply("r1", parent={"author_username": "other", "id": "p1"})
        assert classify.classify_reply(reply) == classify.KEEP
        assert classify.reply_fields(reply, "me_user")["parent_text"] is None

    def test_empty_own_text_is_kept_with_no_text(self):
        reply = _reply("r1", "  ", parent=_parent())
        assert classify.classify_reply(reply) == classify.KEEP
        assert classify.reply_fields(reply, "me_user")["text"] is None


# --------------------------------------------------------------------------- #
# Column values
# --------------------------------------------------------------------------- #
def test_videos_and_thumbnails_stay_in_separate_columns():
    """The old lib merged them, which is why every FE consumer had to guess."""
    fields = classify.content_fields(
        _tweet(
            "t1",
            media_type="VIDEO",
            media_urls=["https://pbs.twimg.com/thumb.jpg"],
            video_urls=["https://video.twimg.com/best.mp4"],
        )
    )
    assert fields["media_urls"] == ["https://pbs.twimg.com/thumb.jpg"]
    assert fields["video_urls"] == ["https://video.twimg.com/best.mp4"]


# --------------------------------------------------------------------------- #
# The façade the MCP server reads through
# --------------------------------------------------------------------------- #
def test_facade_still_serves_both_streams_by_their_old_names(db):
    user = make_user(db)
    connection = make_x_connection(db, user, platform_user_id="1", platform_username="me_user")
    db.add(
        XImportedPost(
            id=uuid.uuid4(), user_id=user.id, social_connection_id=connection.id,
            platform_post_id="t1", text="hello",
        )
    )
    db.add(
        XImportedReply(
            id=uuid.uuid4(), user_id=user.id, social_connection_id=connection.id,
            platform_post_id="r1", text="my answer",
            parent_post_id="p1", parent_text="their post",
        )
    )
    db.commit()

    payload = facade.list_imported_content(db, connection.id)

    assert payload["posts_total"] == 1 and payload["replies_total"] == 1
    assert payload["posts"][0]["id"] == "t1"
    assert payload["replies"][0]["parent"]["text"] == "their post"
    # The two names x_import_mcp imports.
    assert facade._content_base_dict is not None
    assert facade._reply_dict is not None
