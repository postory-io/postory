"""A Facebook Page post id is ``<page id>_<post id>`` (P2-002).

The importer stores it as Meta spells it (``tests/test_x_data_meta.py``), so the
MCP reads that take a post id — ``list_posts(post_id=…)``,
``get_replies_to_answer(post_id=…)``, ``list_received_replies(reply_id=…)`` —
take the id those same tools returned, unchanged (``common.parse_tweet_id``,
read by ``post_refs.check_shape`` too).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.mcp.common import parse_tweet_id
from app.mcp.errors import McpFailure
from app.mcp.post_refs import check_shape, link_platform, named_platform
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

PAGE_ID = "100000000000001"
FB_POST = f"{PAGE_ID}_901"
FB_COMMENT = "901_1234"
_NOW = datetime.now(timezone.utc)


@pytest.mark.parametrize("value", [FB_POST, f"  {FB_POST} ", FB_COMMENT, "1_2"])
def test_a_facebook_id_reads_back_unchanged(value):
    assert parse_tweet_id(value, "post_id") == value.strip()
    assert check_shape(value, "post_id") == value.strip()
    assert link_platform(value) is None and named_platform(value) is None


@pytest.mark.parametrize("value", ["1_", "_1", "1_2_3", "abc_1", "1__2", "1" * 26 + "_1"])
def test_other_underscored_shapes_are_still_refused_naming_facebook(value):
    with pytest.raises(McpFailure) as raised:
        parse_tweet_id(value, "post_id")
    assert "Facebook" in raised.value.message and value not in raised.value.message


@pytest.mark.parametrize("value", ["1_2_3", "not an id"])
def test_check_shape_refusal_names_facebook_ids_too(value):
    with pytest.raises(McpFailure) as raised:
        check_shape(value, "post_id")
    assert "Facebook <page>_<post> id" in raised.value.message
    assert "Instagram" in raised.value.message and value not in raised.value.message


def test_x_threads_and_bluesky_ids_are_unchanged():
    assert parse_tweet_id("1700000000000000011", "post_id") == "1700000000000000011"
    assert parse_tweet_id("https://x.com/a/status/123", "post_id") == "123"
    uri = "at://did:plc:abc/app.bsky.feed.post/3kxyz"
    assert parse_tweet_id(uri, "post_id") == uri


@pytest.mark.db
async def test_the_tools_take_the_facebook_ids_they_return(db, monkeypatch, fake_redis):
    from app.mcp.tools_content import list_posts
    from app.mcp.tools_received import get_replies_to_answer, list_received_replies
    from app.models.x_import import XImportedPost
    from app.models.x_received_reply import XReceivedReply
    from tests.factories import make_connection, make_user
    from tests.unit.mcp._caller import as_caller

    user = make_user(db, is_app_reviewer=True)
    conn = make_connection(db, user, platform="facebook", platform_user_id=PAGE_ID)
    as_caller(monkeypatch, db, user)
    db.add(XImportedPost(
        user_id=user.id, social_connection_id=conn.id, platform_post_id=FB_POST,
        text="page post", posted_at=_NOW - timedelta(days=1),
        permalink="https://www.facebook.com/page/posts/901",
    ))
    db.add(XReceivedReply(
        user_id=user.id, social_connection_id=conn.id, platform_post_id=FB_COMMENT,
        conversation_id=FB_POST, parent_post_id=FB_POST, parent_kind="post",
        parent_text="page post", root_is_mine=True, author_id="u1", author_username="Ann",
        text="great", posted_at=_NOW - timedelta(hours=2),
    ))
    db.flush()

    posts = await list_posts(post_id=FB_POST, connection_id=str(conn.id), refresh=False)
    assert [i["id"] for i in posts["items"]] == [FB_POST]

    replies = await get_replies_to_answer(post_id=FB_POST, connection_id=str(conn.id))
    assert [i["id"] for i in replies["items"]] == [FB_COMMENT]

    one = await list_received_replies(reply_id=FB_COMMENT, connection_id=str(conn.id), refresh=False)
    assert [i["id"] for i in one["items"]] == [FB_COMMENT]
