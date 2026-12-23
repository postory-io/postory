"""The Published feed: every delivery that went out, by when.

D02: a direct publish is a ``publish_tasks`` row, never a ``scheduled_posts``
row, so a feed of scheduled rows alone left every immediate publication out.
A scheduled row sits by its ``published_at`` — a reminder marked
published days before its slot was in no Published list — and the feed pages
by cursor to the first delivery, with no 183-day floor.
"""

from datetime import timedelta

from starlette.testclient import TestClient

from app.models.mcp_oauth import McpOAuthClient, McpOAuthGrant
from app.models.platform_deletion import PlatformDeletion
from app.models.post import Post
from app.services.calendar_history import decode_cursor, list_publications
from app.services.post_variants import PARTS_OVERRIDE_KEY
from tests.factories import (
    auth_headers,
    make_bluesky_connection,
    make_post,
    make_publish_task,
    make_scheduled_post,
    make_user,
    make_x_connection,
)
from tests.support.time import NOW, freeze

START = (NOW - timedelta(days=10)).date()
END = NOW.date()


def _seed(db):
    """One scheduled publish, two direct ones, and direct rows that are no card."""
    user = make_user(db)
    x = make_x_connection(db, user)
    bsky = make_bluesky_connection(db, user)
    post = make_post(db, user, content="went out now", status="published")
    scheduled = make_scheduled_post(db=db, user=user, post=post, connection=x,
                                    scheduled_at=NOW - timedelta(days=3), status="published",
                                    mode="auto", published_at=NOW - timedelta(days=3))
    # Asked for 6 days ago, but it went out 2 days ago: its day is the delivery's.
    on_x = make_publish_task(db, user, post=post, connection=x, status="success",
                             platform_post_id="111", platform_post_url="https://x.com/i/status/111",
                             platform_post_ids=["111"], published_part_count=1,
                             created_at=NOW - timedelta(days=6), completed_at=NOW - timedelta(days=2))
    on_bsky = make_publish_task(db, user, post=post, connection=bsky, platform="bluesky",
                                status="success", platform_post_ids=["at://b/1"],
                                created_at=NOW - timedelta(days=1), completed_at=NOW - timedelta(days=1))
    # Not publications: a failure, one still sending, a meter row of a session
    # publish (no saved post), and a pending scheduled row.
    make_publish_task(db, user, post=post, connection=x, status="failed",
                      created_at=NOW - timedelta(days=1))
    make_publish_task(db, user, post=post, connection=bsky, platform="bluesky", status="publishing",
                      created_at=NOW - timedelta(hours=1))
    make_publish_task(db, user, connection=x, status="success", completed_at=NOW - timedelta(days=1))
    make_scheduled_post(db=db, user=user, post=post, connection=bsky,
                        scheduled_at=NOW - timedelta(days=4), status="failed")
    return user, x, scheduled, on_x, on_bsky


def _ids(page):
    return [(p.scheduled_post or p.direct).id for p in page.publications]


def test_feed_merges_both_paths_newest_delivery_first(db):
    with freeze():
        user, x, scheduled, on_x, on_bsky = _seed(db)
        page = list_publications(db, user.id)
    assert _ids(page) == [on_bsky.id, on_x.id, scheduled.id]
    assert page.next_cursor is None
    x_pub = page.publications[1].direct
    assert page.publications[1].delivered_at == on_x.completed_at
    assert x_pub.content == "went out now"
    assert x_pub.platform_post_url == "https://x.com/i/status/111"
    assert x_pub.social_connection_platform == "x"
    assert x_pub.has_platform_ids is True
    assert x_pub.platform_deleted is False
    assert page.publications[2].scheduled_post.status == "published"


def test_a_reminder_marked_published_early_sits_on_its_real_day(db):
    """The audit's case: due in 3 days, marked published now."""
    with freeze():
        user = make_user(db)
        x = make_x_connection(db, user)
        reminder = make_scheduled_post(
            db=db, user=user, post=make_post(db, user), connection=x, mode="reminder",
            status="published", scheduled_at=NOW + timedelta(days=3), published_at=NOW,
        )
        page = list_publications(db, user.id)
    assert _ids(page) == [reminder.id]
    assert page.publications[0].delivered_at == NOW


def test_pages_reach_a_delivery_years_back_with_no_gap_or_repeat(db):
    with freeze():
        user = make_user(db)
        x = make_x_connection(db, user)
        post = make_post(db, user)
        rows = [
            make_scheduled_post(db=db, user=user, post=post, connection=x, status="published",
                                scheduled_at=NOW - timedelta(days=d), published_at=NOW - timedelta(days=d))
            for d in (1, 40, 200, 400)
        ] + [
            make_publish_task(db, user, post=post, connection=x, status="success",
                              created_at=NOW - timedelta(days=d), completed_at=NOW - timedelta(days=d))
            for d in (2, 300)
        ]
        seen, cursor, pages = [], None, 0
        while True:
            page = list_publications(db, user.id, cursor=cursor, limit=2)
            pages += 1
            seen += _ids(page)
            cursor = page.next_cursor
            if cursor is None:
                break
    newest_first = sorted(rows, key=lambda r: getattr(r, "published_at", None) or r.completed_at, reverse=True)
    assert seen == [r.id for r in newest_first]
    assert pages == 3


def test_account_scope(db):
    with freeze():
        user, x, scheduled, on_x, _ = _seed(db)
        page = list_publications(db, user.id, social_connection_id=x.id)
        none = list_publications(db, user.id, no_account_only=True)
    assert _ids(page) == [on_x.id, scheduled.id]
    assert none.publications == []


def test_a_delivery_deleted_from_its_platform_says_so(db):
    with freeze():
        user, x, _, on_x, _ = _seed(db)
        db.add(PlatformDeletion(user_id=user.id, post_id=on_x.post_id, delivery_kind="direct", delivery_id=on_x.id,
                                part_index=0, platform="x", platform_post_id="111", status="deleted"))
        db.flush()
        page = list_publications(db, user.id, social_connection_id=x.id)
    assert page.publications[0].direct.platform_deleted is True


def test_endpoint_returns_only_the_callers_deliveries_and_pages(client: TestClient, db):
    with freeze():
        user, _, scheduled, on_x, on_bsky = _seed(db)
        _seed(db)
        first = client.get("/api/v1/calendar/history/publications?limit=2", headers=auth_headers(user))
        cursor = first.json()["next_cursor"]
        second = client.get("/api/v1/calendar/history/publications",
                            params={"limit": 2, "cursor": cursor}, headers=auth_headers(user))
        bad = client.get("/api/v1/calendar/history/publications?cursor=nope", headers=auth_headers(user))
    assert first.status_code == 200
    assert [p["direct"]["id"] for p in first.json()["publications"]] == [str(on_bsky.id), str(on_x.id)]
    assert decode_cursor(cursor)[1] == on_x.id
    assert [p["scheduled_post"]["id"] for p in second.json()["publications"]] == [str(scheduled.id)]
    assert second.json()["next_cursor"] is None
    assert bad.status_code == 422


def test_the_grid_reads_a_window_of_direct_deliveries_only(db):
    """The grid reads scheduled rows itself; a "Publish now"
    delivery has none, so it asks for the direct ones in its window."""
    with freeze():
        user, x, scheduled, on_x, on_bsky = _seed(db)
        window = list_publications(
            db, user.id, direct_only=True,
            delivered_from=NOW - timedelta(days=3), delivered_to=NOW - timedelta(hours=36),
        )
        every_direct = list_publications(db, user.id, direct_only=True)
    assert _ids(window) == [on_x.id]
    assert _ids(every_direct) == [on_bsky.id, on_x.id]


def test_the_route_takes_the_window_and_kind(db, client: TestClient):
    with freeze():
        user, x, scheduled, on_x, on_bsky = _seed(db)
        r = client.get(
            "/api/v1/calendar/history/publications",
            params={
                "kind": "direct",
                "date_from": (NOW - timedelta(days=3)).isoformat(),
                "date_to": NOW.isoformat(),
            },
            headers=auth_headers(user),
        )
    assert r.status_code == 200, r.text
    assert [p["direct"]["id"] for p in r.json()["publications"]] == [str(on_bsky.id), str(on_x.id)]


def test_a_direct_thread_stopped_partway_carries_its_code(db, client: TestClient):
    """A Publish now thread stopped part-way settles as success
    with a code; the card reads it to say so. A whole delivery has none."""
    with freeze():
        user, x, scheduled, on_x, on_bsky = _seed(db)
        on_x.published_part_count = 1
        on_x.failure_code = "ai_app_not_authorized"
        db.commit()
        r = client.get("/api/v1/calendar/history/publications", params={"kind": "direct"},
                       headers=auth_headers(user))
    assert r.status_code == 200, r.text
    by_id = {p["direct"]["id"]: p["direct"] for p in r.json()["publications"]}
    assert (by_id[str(on_x.id)]["failure_code"], by_id[str(on_x.id)]["published_part_count"]) == (
        "ai_app_not_authorized", 1,
    )
    assert by_id[str(on_bsky.id)]["failure_code"] is None


def test_a_direct_thread_carries_its_planned_part_count(db, client: TestClient):
    """A Publish now thread's card shows its "N parts" chip, so the
    feed carries the planned count — the whole thread, even when it stopped
    part-way (``published_part_count`` says how many went out)."""
    with freeze():
        user, x, scheduled, on_x, on_bsky = _seed(db)
        db.get(Post, on_x.post_id).per_connection_settings = {str(x.id): {PARTS_OVERRIDE_KEY: ["1/3", "2/3", "3/3"]}}
        on_x.published_part_count = 1
        on_x.failure_code = "ai_app_not_authorized"
        db.commit()
        r = client.get("/api/v1/calendar/history/publications", params={"kind": "direct"},
                       headers=auth_headers(user))
    assert r.status_code == 200, r.text
    by_id = {p["direct"]["id"]: p["direct"] for p in r.json()["publications"]}
    thread, single = by_id[str(on_x.id)], by_id[str(on_bsky.id)]
    assert (thread["is_thread"], thread["part_count"], thread["published_part_count"]) == (True, 3, 1)
    assert (single["is_thread"], single["part_count"]) == (False, 1)


def test_the_feed_loads_only_the_accounts_display_columns(db):
    """No account mirrors (last_posts/last_replies) ride on a feed page, and the
    narrow load costs no query per row: two deliveries and six run the same
    statements, and every card still names its account."""
    from tests.support.assertions import count_queries

    user = make_user(db)
    x = make_x_connection(db, user)
    bsky = make_bluesky_connection(db, user)

    def _seed(n, at):
        for i in range(n):
            post = make_post(db, user, content=f"p{i}", status="published")
            make_scheduled_post(db=db, user=user, post=post, connection=x, scheduled_at=at, status="published",
                                mode="auto", published_at=at + timedelta(minutes=i))
            make_publish_task(db, user, post=post, connection=bsky, platform="bluesky", status="success",
                              platform_post_ids=[f"at://b/{at.day}{i}"], created_at=at,
                              completed_at=at + timedelta(minutes=i, seconds=30))
        db.flush()

    def _page():
        db.expire_all()
        with count_queries(db) as queries:
            page = list_publications(db, user.id)
        return page, queries

    _seed(1, NOW - timedelta(days=3))
    _, few = _page()
    _seed(3, NOW - timedelta(days=2))
    page, many = _page()

    assert len(page.publications) == 8
    assert many.count == few.count, many.report()
    assert not many.matching("last_posts"), many.report()
    # A column the narrow load left out, read later, would be one SELECT by id.
    assert not many.matching("from social_connections where social_connections.id = "), many.report()
    for pub in page.publications:
        if pub.direct:
            assert (pub.direct.social_connection_platform, pub.direct.social_connection_username) == (
                "bluesky", bsky.platform_username)
        else:
            assert pub.scheduled_post.social_connection_username == x.platform_username


def test_a_card_names_who_wrote_the_post_not_who_sent_it(db):
    """The agent's post, scheduled or published now by the user, read "You"."""
    with freeze():
        user = make_user(db)
        x = make_x_connection(db, user)
        app = McpOAuthClient(client_id="app-1", client_data={"client_name": "Claude"})
        db.add(app)
        db.flush()
        grant = McpOAuthGrant(user_id=user.id, client_id="app-1", scopes=["postory:read"], token_version=0)
        db.add(grant)
        db.flush()
        by_agent = make_post(db, user, created_via="chat")
        by_app = make_post(db, user, created_via="mcp", mcp_grant_id=grant.id)
        by_user = make_post(db, user, created_via="web")
        unknown = make_post(db, user, created_via=None)

        def scheduled(post, day, **fields):
            make_scheduled_post(db=db, user=user, post=post, connection=x, status="published",
                                scheduled_at=NOW - timedelta(days=day), published_at=NOW - timedelta(days=day), **fields)

        def direct(post, day, **fields):
            make_publish_task(db, user, post=post, connection=x, status="success", created_at=NOW - timedelta(days=day),
                              completed_at=NOW - timedelta(days=day), **fields)

        scheduled(by_agent, 1, created_via="web")
        scheduled(by_app, 2, created_via="web")
        scheduled(by_user, 3, created_via="mcp", mcp_grant_id=grant.id)
        direct(by_app, 4, created_via="web")
        direct(unknown, 5, created_via="mcp", mcp_grant_id=grant.id)
        page = list_publications(db, user.id)

    rows = [p.scheduled_post or p.direct for p in page.publications]
    assert [(r.post_created_via, r.post_client_kind, r.post_client_label) for r in rows[:3]] == [
        ("chat", None, None), ("mcp", "ai_app", "Claude"), ("web", None, None)]
    # Who scheduled it stays beside it: approvals read that one.
    assert [(r.created_via, r.client_label) for r in rows[:3]] == [("web", None), ("web", None), ("mcp", "Claude")]
    # A post from before provenance was kept: its delivery's own.
    assert [(r.created_via, r.client_kind, r.client_label) for r in rows[3:]] == [("mcp", "ai_app", "Claude")] * 2
