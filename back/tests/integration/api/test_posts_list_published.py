"""GET /api/posts?status=published — the posts list's Published tab.

A post that went out has no status of its own, so the page asks by delivery
(``services/posts/published.py``): a published schedule row or a successful
direct publish. It sorts, pages and date-filters on the latest delivery
(``published_at``), and the account filter keeps deliveries to that account.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from app.models.mcp_oauth import McpOAuthClient, McpOAuthGrant
from app.models.platform_deletion import PlatformDeletion
from tests.factories import make_post, make_publish_task, make_scheduled_post
from tests.factories.connections import make_connection

T0 = datetime(2026, 6, 10, 12, 0, tzinfo=timezone.utc)


def _published(client, headers, **params):
    query = "&".join(f"{k}={v}" for k, v in {"status": "published", **params}.items())
    resp = client.get(f"/api/posts?{query}", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_lists_posts_that_went_out_newest_delivery_first(client, db, user, as_user, x_connection):
    scheduled = make_post(db, user, status="archived", content="went out on schedule")
    make_scheduled_post(db, user, scheduled, x_connection, status="published", published_at=T0)
    direct = make_post(db, user, status="archived", content="went out now")
    make_publish_task(db, user, post=direct, connection=x_connection, status="success",
                      completed_at=T0 + timedelta(days=1))
    pending = make_post(db, user, status="scheduled", content="still due")
    make_scheduled_post(db, user, pending, x_connection, status="pending")
    archived_draft = make_post(db, user, status="archived", content="never sent")
    db.commit()

    body = _published(client, as_user)
    assert [p["id"] for p in body["posts"]] == [str(direct.id), str(scheduled.id)]
    assert body["posts"][0]["published_at"].startswith("2026-06-11")
    ids = {p["id"] for p in body["posts"]}
    assert str(pending.id) not in ids and str(archived_draft.id) not in ids


def test_a_post_sits_at_its_latest_delivery_and_pages_by_it(client, db, user, as_user, x_connection):
    other = make_connection(db, user, platform="threads")
    older = make_post(db, user, status="archived")
    make_scheduled_post(db, user, older, x_connection, status="published", published_at=T0)
    twice = make_post(db, user, status="archived")
    make_scheduled_post(db, user, twice, x_connection, status="published", published_at=T0 - timedelta(days=5))
    make_scheduled_post(db, user, twice, other, status="published", published_at=T0 + timedelta(hours=1))
    db.commit()

    first = _published(client, as_user, limit=1)
    assert [p["id"] for p in first["posts"]] == [str(twice.id)]
    assert first["has_more"] is True
    second = _published(client, as_user, limit=1, cursor=first["next_cursor"])
    assert [p["id"] for p in second["posts"]] == [str(older.id)]
    assert second["has_more"] is False


def test_account_and_date_filters_read_the_deliveries(client, db, user, as_user, x_connection):
    other = make_connection(db, user, platform="threads")
    on_x = make_post(db, user, status="archived")
    make_scheduled_post(db, user, on_x, x_connection, status="published", published_at=T0)
    on_threads = make_post(db, user, status="archived")
    make_scheduled_post(db, user, on_threads, other, status="published", published_at=T0 + timedelta(days=3))
    db.commit()

    by_account = _published(client, as_user, connection_id=str(other.id))
    assert [p["id"] for p in by_account["posts"]] == [str(on_threads.id)]

    window = _published(client, as_user, date_from="2026-06-09T00:00:00Z", date_to="2026-06-11T00:00:00Z")
    assert [p["id"] for p in window["posts"]] == [str(on_x.id)]


def test_other_lists_carry_no_published_at(client, db, user, as_user):
    make_post(db, user, status="draft")
    db.commit()
    resp = client.get("/api/posts?status=draft", headers=as_user)
    assert resp.status_code == 200
    assert all(p["published_at"] is None for p in resp.json()["posts"])
    assert all(p["published_deliveries"] == [] for p in resp.json()["posts"])


def _grant(db, user, name):
    client_id = f"client-{uuid.uuid4().hex[:8]}"
    db.add(McpOAuthClient(client_id=client_id, client_data={"client_id": client_id, "client_name": name}))
    db.flush()
    grant = McpOAuthGrant(id=uuid.uuid4(), user_id=user.id, client_id=client_id,
                          scopes=["postory:read"], token_version=user.token_version or 0)
    db.add(grant)
    db.flush()
    return grant


def test_each_copy_says_where_when_and_how_it_went_out(client, db, user, as_user, x_connection):
    """The card's per-delivery rows: the table it came from, when it went out, its
    permalink, and who asked for it (an AI app by name, an API call, the web)."""
    threads = make_connection(db, user, platform="threads")
    claude = _grant(db, user, "Claude")
    post = make_post(db, user, status="archived")
    sched = make_scheduled_post(db, user, post, x_connection, status="published", published_at=T0,
                                platform_post_url="https://x.com/a/status/1", created_via="mcp",
                                mcp_grant_id=claude.id)
    now = make_publish_task(db, user, post=post, connection=threads, status="success",
                            completed_at=T0 + timedelta(hours=2), created_via="web",
                            platform_post_url="https://www.threads.net/@a/post/2")
    api_post = make_post(db, user, status="archived")
    make_publish_task(db, user, post=api_post, connection=x_connection, status="success",
                      completed_at=T0 - timedelta(days=1), created_via="api")
    db.commit()

    body = _published(client, as_user)
    first, second = body["posts"]
    assert first["id"] == str(post.id)
    assert [(d["kind"], d["id"], d["platform"]) for d in first["published_deliveries"]] == [
        ("direct", str(now.id), "threads"),
        ("scheduled", str(sched.id), "x"),
    ]
    direct, scheduled = first["published_deliveries"]
    assert direct["published_at"].startswith("2026-06-10T14:00")
    assert direct["platform_post_url"] == "https://www.threads.net/@a/post/2"
    assert (direct["created_via"], direct["client_kind"]) == ("web", None)
    assert scheduled["platform_post_url"] == "https://x.com/a/status/1"
    assert (scheduled["created_via"], scheduled["client_kind"], scheduled["client_label"]) == (
        "mcp", "ai_app", "Claude",
    )
    (api,) = second["published_deliveries"]
    assert (api["kind"], api["created_via"], api["platform_post_url"]) == ("direct", "api", None)


def test_a_copy_deleted_from_its_platform_keeps_its_row_but_no_link(client, db, user, as_user, x_connection):
    post = make_post(db, user, status="archived")
    row = make_scheduled_post(db, user, post, x_connection, status="published", published_at=T0,
                              platform_post_id="1", platform_post_url="https://x.com/a/status/1")
    db.add(PlatformDeletion(user_id=user.id, social_connection_id=x_connection.id, platform="x",
                            post_id=post.id, delivery_kind="scheduled", delivery_id=row.id,
                            platform_post_id="1", part_index=0, status="deleted"))
    db.commit()

    (card,) = _published(client, as_user)["posts"]
    (delivery,) = card["published_deliveries"]
    assert delivery["id"] == str(row.id) and delivery["platform_post_url"] is None
    assert delivery["platform_deleted"] is True  # the card says "Deleted from X"


def test_a_publish_now_copy_deleted_from_its_platform_names_its_account(client, db, user, as_user, x_connection):
    """The composer says "Deleted from X" on an account the post
    went to only directly once every such copy was deleted there by Postory."""
    threads = make_connection(db, user, platform="threads")
    bluesky = make_connection(db, user, platform="bluesky")
    post = make_post(db, user, status="archived")
    gone = make_publish_task(db, user, post=post, connection=x_connection, status="success", completed_at=T0)
    make_publish_task(db, user, post=post, connection=threads, status="success", completed_at=T0)
    # Bluesky went out twice: one copy deleted, one still live.
    twice = make_publish_task(db, user, post=post, connection=bluesky, status="success", completed_at=T0)
    make_publish_task(db, user, post=post, connection=bluesky, status="success", completed_at=T0)
    for task, conn in ((gone, x_connection), (twice, bluesky)):
        db.add(PlatformDeletion(user_id=user.id, social_connection_id=conn.id, platform=conn.platform,
                                post_id=post.id, delivery_kind="direct", delivery_id=task.id,
                                platform_post_id=f"p-{task.id}", part_index=0, status="deleted"))
    db.commit()

    single = client.get(f"/api/posts/{post.id}", headers=as_user).json()
    assert single["platform_deleted_connection_ids"] == [str(x_connection.id)]
    (card,) = _published(client, as_user)["posts"]
    assert card["platform_deleted_connection_ids"] == [str(x_connection.id)]


def test_the_account_filter_keeps_only_that_accounts_copies(client, db, user, as_user, x_connection):
    threads = make_connection(db, user, platform="threads")
    post = make_post(db, user, status="archived")
    make_scheduled_post(db, user, post, x_connection, status="published", published_at=T0)
    make_scheduled_post(db, user, post, threads, status="published", published_at=T0)
    db.commit()

    (card,) = _published(client, as_user, connection_id=str(threads.id))["posts"]
    assert [d["platform"] for d in card["published_deliveries"]] == ["threads"]



def test_a_copy_stopped_partway_carries_its_code_on_either_table(client, db, user, as_user, x_connection):
    """A thread that stopped part-way went out (success /
    published) with a code; the Published strip reads it from the copy itself."""
    threads = make_connection(db, user, platform="threads")
    post = make_post(db, user, status="archived")
    direct = make_publish_task(db, user, post=post, connection=x_connection, status="success",
                               completed_at=T0 + timedelta(hours=1), published_part_count=2,
                               failure_code="ai_app_not_authorized")
    sched = make_scheduled_post(db, user, post, threads, status="published", published_at=T0,
                                published_part_count=1, failure_code="ai_app_revoked")
    whole = make_publish_task(db, user, post=post, connection=threads, status="success",
                              completed_at=T0 - timedelta(hours=1), published_part_count=3)
    db.commit()

    (card,) = _published(client, as_user)["posts"]
    got = {d["id"]: (d["kind"], d["published_part_count"], d["failure_code"]) for d in card["published_deliveries"]}
    assert got == {
        str(direct.id): ("direct", 2, "ai_app_not_authorized"),
        str(sched.id): ("scheduled", 1, "ai_app_revoked"),
        str(whole.id): ("direct", 3, None),
    }


def test_the_delivery_rows_load_only_the_accounts_display_columns(client, db, user, as_user, x_connection):
    """The delivery joins carry no account mirrors (last_posts/last_replies, up to
    ~1 MB per joined row), and the narrow load costs no query per row: two pages,
    two posts against six, run the same statements and still name each account."""
    from tests.support.assertions import count_queries

    threads = make_connection(db, user, platform="threads", platform_username="thr",
                              platform_avatar_url="https://example.com/thr.jpg")

    def _seed(n, at):
        for i in range(n):
            post = make_post(db, user, status="archived")
            make_scheduled_post(db, user, post, x_connection, status="published", published_at=at + timedelta(minutes=i))
            make_publish_task(db, user, post=post, connection=threads, status="success",
                              completed_at=at + timedelta(minutes=i, seconds=30))
        db.commit()

    def _page():
        db.expire_all()
        with count_queries(db) as queries:
            body = _published(client, as_user)
        return body, queries

    _seed(2, T0)
    small, few = _page()
    _seed(4, T0 + timedelta(days=1))
    big, many = _page()

    assert len(big["posts"]) == 6
    assert many.count == few.count, many.report()
    joins = many.matching("join social_connections")
    assert joins and not [s for s in joins if "last_posts" in s.lower()], many.report()
    # A column the narrow load left out, read later, would be one SELECT by id.
    assert not many.matching("from social_connections where social_connections.id = "), many.report()
    for card in big["posts"]:
        by_kind = {d["kind"]: d for d in card["published_deliveries"]}
        assert by_kind["direct"]["username"] == "thr"
        assert by_kind["direct"]["avatar_url"] == "https://example.com/thr.jpg"
        assert by_kind["scheduled"]["username"] == x_connection.platform_username
