"""Integration tests for ``app.api.routes.notifications``.

Base path ``/api/v1/notifications``. These pin the HTTP contract on top of the service:
auth on every route, the pagination/`has_more` arithmetic, tenant isolation over the
wire, and — the sharp edge — the two destructive endpoints. ``POST /delete`` with an
empty body deletes *everything the caller owns*; ``{"ids": []}`` must delete *nothing*.
Those two must never converge, and neither may touch another tenant's rows.

The routes only read/mark/delete, so nothing here fans out to Telegram; rows are built
directly so the tests don't depend on ``upsert``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import Session

from app.models.notification import Notification
from tests.factories import auth_headers, make_user

pytestmark = pytest.mark.integration

BASE = "/api/v1/notifications"
_UTC = timezone.utc
_T0 = datetime(2026, 7, 15, 10, 30, tzinfo=_UTC)


def _notif(db, user, *, read_at=None, created_at=None, type="generic",
           title="t", body=None, data=None) -> Notification:
    n = Notification(
        user_id=user.id, type=type, title=title, body=body, data=data,
        dedup_key=None, read_at=read_at,
    )
    if created_at is not None:
        n.created_at = created_at
    db.add(n)
    db.flush()
    return n


def _count(db, user) -> int:
    return db.query(Notification).filter(Notification.user_id == user.id).count()


# --------------------------------------------------------------------------- #
# Auth gate
# --------------------------------------------------------------------------- #
class TestAuth:
    @pytest.mark.parametrize(
        "method,path,body",
        [
            ("get", "", None),
            ("get", "/recent", None),
            ("get", "/unread-count", None),
            ("post", "/mark-read", {}),
            ("post", "/delete", {}),
        ],
    )
    def test_every_route_requires_a_token(self, client, method, path, body):
        """No Authorization header is 401 on all five routes."""
        fn = getattr(client, method)
        resp = fn(f"{BASE}{path}", json=body) if body is not None else fn(f"{BASE}{path}")
        assert resp.status_code == 401

    def test_unverified_email_is_rejected(self, client, db, unverified_user):
        """get_current_active_user blocks an unverified account."""
        resp = client.get(BASE, headers=auth_headers(unverified_user))
        assert resp.status_code == 401
        assert resp.json()["detail"] == "Email not verified"

    def test_banned_user_is_forbidden(self, client, db, banned_user):
        """A banned account is 403, not merely unauthenticated."""
        resp = client.get(BASE, headers=auth_headers(banned_user))
        assert resp.status_code == 403


# --------------------------------------------------------------------------- #
# GET "" — list + pagination shape
# --------------------------------------------------------------------------- #
class TestList:
    def test_list_shape_and_has_more_true(self, client, db, user):
        """Page 2 of 25 returns 10 items, echoes the query, and has_more is True."""
        for i in range(25):
            _notif(db, user, created_at=_T0 - timedelta(minutes=i))
        resp = client.get(
            BASE, params={"page": 2, "page_size": 10}, headers=auth_headers(user)
        )
        assert resp.status_code == 200
        body = resp.json()
        assert len(body["items"]) == 10
        assert body["total"] == 25
        assert body["page"] == 2
        assert body["page_size"] == 10
        assert body["has_more"] is True

    def test_has_more_false_on_exact_last_page(self, client, db, user):
        """has_more is `page*page_size < total`; the exact last page is False."""
        for i in range(20):
            _notif(db, user, created_at=_T0 - timedelta(minutes=i))
        resp = client.get(
            BASE, params={"page": 2, "page_size": 10}, headers=auth_headers(user)
        )
        assert resp.status_code == 200
        assert resp.json()["has_more"] is False

    @pytest.mark.parametrize("params", [{"page": 0}, {"page_size": 101}, {"page_size": 0}])
    def test_query_bounds_are_422(self, client, db, user, params):
        """Query(ge=1, le=100) rejects out-of-range paging at the edge."""
        resp = client.get(BASE, params=params, headers=auth_headers(user))
        assert resp.status_code == 422

    def test_serialization_of_null_fields(self, client, db, user):
        """body/data/read_at serialize as null; created_at is an offset ISO string."""
        _notif(db, user, body=None, data=None, read_at=None)
        resp = client.get(BASE, headers=auth_headers(user))
        assert resp.status_code == 200
        row = resp.json()["items"][0]
        assert row["body"] is None
        assert row["data"] is None
        assert row["read_at"] is None
        parsed = datetime.fromisoformat(row["created_at"])
        assert parsed.tzinfo is not None

    def test_list_is_tenant_scoped(self, client, db, user, second_user):
        """A's list and unread-count never include B's rows."""
        for _ in range(2):
            _notif(db, user)
        b_ids = {str(_notif(db, second_user).id) for _ in range(3)}

        resp = client.get(BASE, params={"page_size": 100}, headers=auth_headers(user))
        assert resp.status_code == 200
        listed = {r["id"] for r in resp.json()["items"]}
        assert listed.isdisjoint(b_ids)
        assert resp.json()["total"] == 2

        count = client.get(f"{BASE}/unread-count", headers=auth_headers(user))
        assert count.json()["count"] == 2


class TestRecentValidation:
    @pytest.mark.parametrize("limit,expected", [(0, 422), (21, 422), (20, 200)])
    def test_limit_bounds(self, client, db, user, limit, expected):
        """/recent's limit is Query(ge=1, le=20)."""
        resp = client.get(
            f"{BASE}/recent", params={"limit": limit}, headers=auth_headers(user)
        )
        assert resp.status_code == expected


# --------------------------------------------------------------------------- #
# POST /mark-read — the ids=None vs ids=[] distinction, over HTTP
# --------------------------------------------------------------------------- #
class TestMarkRead:
    def test_mark_read_with_ids_returns_recomputed_unread(self, client, db, user):
        """Marking 2 of 3 unread leaves 1; the body is the recomputed count."""
        rows = [_notif(db, user) for _ in range(3)]
        ids = [str(rows[0].id), str(rows[1].id)]
        resp = client.post(
            f"{BASE}/mark-read", json={"ids": ids}, headers=auth_headers(user)
        )
        assert resp.status_code == 200
        assert resp.json() == {"count": 1}

    def test_empty_body_marks_all(self, client, db, user):
        """An omitted `ids` means "all": unread drops to 0."""
        for _ in range(3):
            _notif(db, user)
        resp = client.post(f"{BASE}/mark-read", json={}, headers=auth_headers(user))
        assert resp.status_code == 200
        assert resp.json() == {"count": 0}

    def test_empty_ids_list_marks_nothing(self, client, db, user):
        """{"ids": []} marks nothing; all 3 stay unread. The critical distinction."""
        for _ in range(3):
            _notif(db, user)
        resp = client.post(
            f"{BASE}/mark-read", json={"ids": []}, headers=auth_headers(user)
        )
        assert resp.status_code == 200
        assert resp.json() == {"count": 3}

    def test_malformed_ids_are_422_and_mutate_nothing(self, client, db, user):
        """A non-UUID id is rejected by the schema before anything is touched."""
        rows = [_notif(db, user) for _ in range(3)]
        resp = client.post(
            f"{BASE}/mark-read", json={"ids": ["not-a-uuid"]}, headers=auth_headers(user)
        )
        assert resp.status_code == 422
        db.expire_all()
        assert all(db.get(Notification, n.id).read_at is None for n in rows)


# --------------------------------------------------------------------------- #
# POST /delete — the destructive default
# --------------------------------------------------------------------------- #
class TestDelete:
    def test_empty_body_deletes_all_of_caller_only(self, client, db, user, second_user):
        """{} deletes every row the caller owns; the peer tenant is untouched."""
        for _ in range(4):
            _notif(db, user)
        for _ in range(2):
            _notif(db, second_user)
        resp = client.post(f"{BASE}/delete", json={}, headers=auth_headers(user))
        assert resp.status_code == 200
        assert resp.json() == {"count": 0}
        assert _count(db, user) == 0
        assert _count(db, second_user) == 2

    def test_cross_tenant_id_deletes_nothing(self, client, db, user, second_user):
        """Passing another tenant's id over HTTP deletes none of their rows."""
        b_row = _notif(db, second_user)
        resp = client.post(
            f"{BASE}/delete", json={"ids": [str(b_row.id)]}, headers=auth_headers(user)
        )
        assert resp.status_code == 200
        assert db.get(Notification, b_row.id) is not None
