"""GET /api/posts — the loader options that keep the list query lean (P3).

The list query joins `SocialConnection` as a full entity but reads exactly three
scalars from it, and `Post.media` is `lazy="joined"` even though the handler
batch-loads media separately and always passes it in. Left alone that shipped
`last_posts` / `last_replies` (hundreds of KB per row) and Fernet-decrypted the
OAuth token columns on every page, plus a `post_media` fan-out join that re-emits
the whole `Post` + `SocialConnection` column set per duplicated row.

These tests pin both halves: the payload the endpoint must still produce, and the
SQL it must no longer emit.
"""

from __future__ import annotations

from tests.factories import make_post, make_post_media, make_thread_post, make_x_connection
from tests.support.assertions import count_queries


def _posts_by_id(response) -> dict:
    assert response.status_code == 200, response.text
    return {p["id"]: p for p in response.json()["posts"]}


def test_list_posts_keeps_media_grouping_and_connection_fields(client, db, user, as_user):
    """`load_only` + `lazyload` must not change the response: part-1 media stays on
    the post, segment media stays on its segment, and the three connection scalars
    are populated for a connected post / None for an unconnected one."""
    conn = make_x_connection(
        db, user, platform_avatar_url="https://cdn.test.postory/avatar.png"
    )
    connected = make_thread_post(
        db, user, parts=("part one", "part two"), social_connection_id=conn.id
    )
    segment = connected.segments[0]
    part1 = make_post_media(db, connected, status="uploaded", segment_id=None, position=0)
    seg_media = make_post_media(
        db, connected, status="uploaded", segment_id=segment.id, position=1
    )
    unconnected = make_post(db, user, status="draft")
    db.commit()

    posts = _posts_by_id(client.get("/api/posts?status=draft", headers=as_user))

    body = posts[str(connected.id)]
    assert [m["id"] for m in body["media"]] == [str(part1.id)]
    assert len(body["segments"]) == 1
    assert [m["id"] for m in body["segments"][0]["media"]] == [str(seg_media.id)]
    assert body["social_connection_platform"] == "x"
    assert body["social_connection_username"] == conn.platform_username
    assert body["social_connection_avatar_url"] == "https://cdn.test.postory/avatar.png"

    orphan = posts[str(unconnected.id)]
    assert orphan["social_connection_platform"] is None
    assert orphan["social_connection_username"] is None
    assert orphan["social_connection_avatar_url"] is None


def test_list_posts_does_not_select_connection_blobs_or_join_media(client, db, user, as_user):
    """The perf property itself: no `last_posts`/`last_replies`/token columns in any
    emitted statement, and no `post_media` fan-out join on the paged query."""
    conn = make_x_connection(
        db,
        user,
        last_posts={"posts": [{"id": str(i), "text": "x" * 200} for i in range(50)]},
        last_replies={"replies": [{"id": str(i)} for i in range(50)]},
    )
    for i in range(3):
        p = make_post(db, user, status="draft", social_connection_id=conn.id)
        make_post_media(db, p, status="uploaded", position=i)
    db.commit()

    with count_queries(db) as queries:
        resp = client.get("/api/posts?status=draft&limit=20", headers=as_user)

    assert resp.status_code == 200, resp.text
    assert len(resp.json()["posts"]) == 3
    assert not queries.matching("last_posts"), queries.report()
    assert not queries.matching("last_replies"), queries.report()
    assert not queries.matching("social_connections.access_token"), queries.report()
    assert not queries.matching("social_connections.refresh_token"), queries.report()
    # lazy="joined" on Post.media wrapped the paged query in an anon subquery and
    # LEFT OUTER JOINed post_media outside it; the batch load is a plain SELECT.
    assert not queries.matching("left outer join post_media"), queries.report()
