"""The calendar's items: the label filter (``label_id``,
repeatable, any-of), ``labels``, ``platform_deleted``, the repeat fields and the
delivery stats popover's ``GET /api/v1/scheduled-posts/{id}/stats``."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.models.metric_day import PostMetricDay
from app.models.platform_deletion import PlatformDeletion
from app.models.post_label import PostLabel, PostLabelLink
from app.models.x_import import XImportedPost
from tests.factories import (
    auth_headers,
    make_bluesky_connection,
    make_post,
    make_scheduled_post,
    make_user,
    make_x_connection,
)

pytestmark = pytest.mark.db

LIST = "/api/v1/scheduled-posts/"
NOW = datetime.now(timezone.utc)
TODAY = date.today()


def _label(db, user, name, color="spot"):
    label = PostLabel(user_id=user.id, name=name, color=color)
    db.add(label)
    db.flush()
    return label


def _tag(db, post, *labels):
    for label in labels:
        db.add(PostLabelLink(post_id=post.id, label_id=label.id))
    db.flush()


def _row(db, user, conn, **kw):
    post = make_post(db, user, status=kw.pop("post_status", "scheduled"), **kw.pop("post_kw", {}))
    return post, make_scheduled_post(db, user, post, conn, **kw)


def _ids(resp) -> set[str]:
    assert resp.status_code == 200, resp.text
    return {row["id"] for row in resp.json()["scheduled_posts"]}


def test_label_filter_is_any_of_and_items_carry_labels(client, db):
    user = make_user(db)
    conn = make_x_connection(db, user)
    launch, promo, idle = _label(db, user, "Launch"), _label(db, user, "promo", "run"), _label(db, user, "idle")
    p1, r1 = _row(db, user, conn)
    p2, r2 = _row(db, user, conn)
    _p3, r3 = _row(db, user, conn)
    _tag(db, p1, launch, promo)
    _tag(db, p2, promo)
    headers = auth_headers(user)

    assert _ids(client.get(LIST, headers=headers)) == {str(r1.id), str(r2.id), str(r3.id)}
    assert _ids(client.get(LIST, params={"label_id": str(launch.id)}, headers=headers)) == {str(r1.id)}
    both = client.get(LIST, params=[("label_id", str(launch.id)), ("label_id", str(promo.id))], headers=headers)
    assert _ids(both) == {str(r1.id), str(r2.id)}
    assert _ids(client.get(LIST, params={"label_id": str(idle.id)}, headers=headers)) == set()

    rows = {row["id"]: row for row in client.get(LIST, headers=headers).json()["scheduled_posts"]}
    # By name, case-insensitively; colour is the palette token.
    assert [(lab["name"], lab["color"]) for lab in rows[str(r1.id)]["labels"]] == [("Launch", "spot"), ("promo", "run")]
    assert rows[str(r3.id)]["labels"] == []


def test_another_users_label_matches_nothing(client, db):
    user, other = make_user(db), make_user(db)
    conn = make_x_connection(db, user)
    post, _row_ = _row(db, user, conn)
    foreign = _label(db, other, "theirs")
    # Even linked by hand to this user's post, a foreign id filters by link only;
    # a label of another user is never linked through the API (404 there).
    resp = client.get(LIST, params={"label_id": str(foreign.id)}, headers=auth_headers(user))
    assert _ids(resp) == set()
    assert client.get(LIST, params={"label_id": "not-a-uuid"}, headers=auth_headers(user)).status_code == 422


def test_platform_deleted_reads_the_root_part(client, db):
    user = make_user(db)
    conn = make_x_connection(db, user)
    _p1, gone = _row(db, user, conn, status="published", platform_post_ids=["11", "12"], platform_post_id="11",
                     platform_post_url="https://x.com/a/status/11")
    _p2, partly = _row(db, user, conn, status="published", platform_post_ids=["21", "22"], platform_post_id="21")
    _p3, live = _row(db, user, conn, status="published", platform_post_ids=["31"], platform_post_id="31")

    def deletion(row, pid, index, status):
        db.add(PlatformDeletion(
            user_id=user.id, social_connection_id=conn.id, platform="x", post_id=row.post_id,
            delivery_kind="scheduled", delivery_id=row.id, platform_post_id=pid, part_index=index,
            status=status,
        ))

    deletion(gone, "12", 1, "deleted")
    deletion(gone, "11", 0, "already_gone")
    deletion(partly, "22", 1, "deleted")
    deletion(partly, "21", 0, "failed")
    db.flush()

    rows = {row["id"]: row for row in client.get(LIST, headers=auth_headers(user)).json()["scheduled_posts"]}
    assert rows[str(gone.id)]["platform_deleted"] is True
    assert rows[str(partly.id)]["platform_deleted"] is False
    assert rows[str(live.id)]["platform_deleted"] is False
    # The single read agrees (no primed page: one query of its own).
    one = client.get(f"{LIST}{gone.id}", headers=auth_headers(user)).json()
    assert one["platform_deleted"] is True


def test_repeat_origin_and_copy(client, db):
    user = make_user(db)
    conn = make_x_connection(db, user)
    until = NOW + timedelta(days=30)
    origin, origin_row = _row(db, user, conn, post_kw={"repeat_interval": "1d", "repeat_until": until})
    _copy, copy_row = _row(db, user, conn, created_via="repeat",
                           post_kw={"repeat_source_id": origin.id, "repeat_occurrence_at": NOW + timedelta(days=1)})

    rows = {row["id"]: row for row in client.get(LIST, headers=auth_headers(user)).json()["scheduled_posts"]}
    assert rows[str(origin_row.id)]["repeat_interval"] == "1d"
    assert datetime.fromisoformat(rows[str(origin_row.id)]["repeat_until"]) == until
    assert rows[str(copy_row.id)]["repeat_interval"] is None
    assert rows[str(copy_row.id)]["created_via"] == "repeat"
    # A web row names no client.
    assert rows[str(origin_row.id)]["client_kind"] is None and rows[str(origin_row.id)]["client_label"] is None


def _archived(db, conn, pid, **counts):
    db.add(XImportedPost(
        user_id=conn.user_id, social_connection_id=conn.id, platform_post_id=pid, text="a post",
        posted_at=NOW - timedelta(days=6), permalink=f"https://example.test/{pid}", **counts,
    ))
    db.flush()


def _day(db, conn, pid, days_ago, **counts):
    day = TODAY - timedelta(days=days_ago)
    db.add(PostMetricDay(
        user_id=conn.user_id, social_connection_id=conn.id, stream="posts", platform_post_id=pid,
        day=day, posted_at=NOW - timedelta(days=6),
        observed_at=datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc), **counts,
    ))
    db.flush()


def test_stats_of_a_published_x_delivery(client, db):
    user = make_user(db)
    conn = make_x_connection(db, user)
    pid = str(uuid4().int)[:19]
    _post, row = _row(db, user, conn, status="published", platform_post_ids=[pid], platform_post_id=pid)
    _archived(db, conn, pid, views=200, likes=10, replies=4, reposts=3, quotes=1)
    _day(db, conn, pid, 40, views=5, likes=1, replies=0, reposts=0, quotes=0)
    _day(db, conn, pid, 2, views=120, likes=6, replies=2, reposts=1, quotes=0)
    _day(db, conn, pid, 0, views=200, likes=10, replies=4, reposts=3, quotes=1)

    resp = client.get(f"{LIST}{row.id}/stats", headers=auth_headers(user))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["metrics_available"] is True and body["views_available"] is True
    assert body["totals"] == {"views": 200, "likes": 10, "replies": 4, "reposts": 3, "quotes": 1}
    assert [d["date"] for d in body["daily"]] == [(TODAY - timedelta(days=2)).isoformat(), TODAY.isoformat()]
    assert body["daily"][-1]["views"] == 200
    assert body["history_since"] == (TODAY - timedelta(days=40)).isoformat()


def test_stats_bluesky_has_no_views_and_unpublished_has_none(client, db):
    user = make_user(db)
    conn = make_bluesky_connection(db, user)
    pid = "at://did:plc:abc/app.bsky.feed.post/3k"
    _post, row = _row(db, user, conn, status="published", platform_post_ids=[pid], platform_post_id=pid)
    _archived(db, conn, pid, likes=3, replies=1, reposts=0, quotes=0)
    _day(db, conn, pid, 1, likes=3, replies=1, reposts=0, quotes=0)

    body = client.get(f"{LIST}{row.id}/stats", headers=auth_headers(user)).json()
    assert body["views_available"] is False
    assert body["totals"]["views"] is None and body["totals"]["likes"] == 3
    assert "views" not in body["daily"][0] or body["daily"][0]["views"] is None

    _p, pending = _row(db, user, conn)
    pend = client.get(f"{LIST}{pending.id}/stats", headers=auth_headers(user)).json()
    assert pend["metrics_available"] is False and pend["daily"] == []


def test_stats_carry_no_auto_update_switch(client, db):
    """No numbers and no switch: auto-update is retired."""
    user = make_user(db)
    conn = make_x_connection(db, user)
    _post, row = _row(db, user, conn, status="published", platform_post_id="77")

    body = client.get(f"{LIST}{row.id}/stats", headers=auth_headers(user)).json()
    assert body["metrics_available"] is False and "autoupdate_enabled" not in body


def test_stats_of_another_users_delivery_is_404(client, db):
    user, other = make_user(db), make_user(db)
    conn = make_x_connection(db, user)
    _post, row = _row(db, user, conn, status="published", platform_post_id="1")
    assert client.get(f"{LIST}{row.id}/stats", headers=auth_headers(other)).status_code == 404
    assert client.get(f"{LIST}{uuid4()}/stats", headers=auth_headers(user)).status_code == 404
