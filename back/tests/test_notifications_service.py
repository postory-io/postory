"""Integration tests for ``app.services.notifications`` — the single write path plus
the whole read/mark/delete surface.

Why these matter: ``upsert`` is ``INSERT ... ON CONFLICT (user_id, type, dedup_key)
DO NOTHING RETURNING id`` against the partial-unique index ``uq_notifications_dedup``
(covers ``dedup_key IS NOT NULL`` only). Every producer branches on the ``None`` the
conflict path returns to decide whether to *also* send an email, so a replay that
silently returned the row (or reset ``read_at``) would double-notify and un-read a row
the user already dismissed. The read/mutate helpers are the destructive surface: an
``ids=[]`` that collapses into "all", or a ``_base_query`` that drops the ``user_id``
scope, leaks or wipes another tenant's rows.

Fan-out is monkeypatched at ``app.tasks.telegram_send.enqueue_notification`` — the lazy
import inside ``upsert`` makes that module attribute the only seam, and it keeps the
in-process ``.delay()`` off the real broker.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import Session

from app.models.notification import Notification
from app.services import notifications as svc

pytestmark = pytest.mark.db

_UTC = timezone.utc
_BASE = datetime(2026, 7, 15, 10, 30, tzinfo=_UTC)


@pytest.fixture(autouse=True)
def enqueue_calls(monkeypatch):
    """Record the Telegram fan-out instead of letting ``upsert`` reach the broker.

    Autouse so *every* test in the file is broker-safe; requestable by name for the
    two tests that assert on what was enqueued.
    """
    calls: list[tuple] = []
    monkeypatch.setattr(
        "app.tasks.telegram_send.enqueue_notification",
        lambda *a, **kw: calls.append((a, kw)),
    )
    return calls


def _notif(
    db: Session,
    user,
    *,
    type: str = "generic",
    title: str = "t",
    body: str | None = None,
    data: dict | None = None,
    dedup_key: str | None = None,
    read_at: datetime | None = None,
    created_at: datetime | None = None,
) -> Notification:
    """Insert a notification row directly (bypassing ``upsert``) so a test can control
    ``created_at`` / ``read_at`` — ``upsert`` exposes neither and ``func.now()`` is frozen
    for the whole outer transaction, so rows built through it would all tie on time."""
    n = Notification(
        user_id=user.id,
        type=type,
        title=title,
        body=body,
        data=data,
        dedup_key=dedup_key,
        read_at=read_at,
    )
    if created_at is not None:
        n.created_at = created_at
    db.add(n)
    db.flush()
    return n


def _rows_for(db: Session, user) -> list[Notification]:
    return (
        db.query(Notification)
        .filter(Notification.user_id == user.id)
        .order_by(Notification.created_at.desc())
        .all()
    )


# --------------------------------------------------------------------------- #
# upsert — write path + dedup contract
# --------------------------------------------------------------------------- #
class TestUpsert:
    def test_insert_returns_row_and_persists_one(self, db: Session, user):
        """A first upsert writes exactly one unread row carrying the payload."""
        data = {"post_id": "abc"}
        n = svc.upsert(
            db, user.id, type="post_failed", dedup_key="k1",
            title="Post failed", body="the body", data=data,
        )
        assert n is not None
        assert n.type == "post_failed"
        assert n.title == "Post failed"
        assert n.body == "the body"
        assert n.data == data
        assert n.read_at is None
        assert len(_rows_for(db, user)) == 1

    def test_fans_out_to_telegram_once(self, db: Session, user, enqueue_calls):
        """The fan-out forwards (user_id, type, title, body, data), no dedup_key."""
        data = {"x": 1}
        svc.upsert(
            db, user.id, type="post_failed", dedup_key="k1",
            title="Post failed", body="b", data=data,
        )
        assert enqueue_calls == [
            ((str(user.id), "post_failed", "Post failed", "b", data), {})
        ]

    def test_second_identical_upsert_dedups(self, db: Session, user):
        """Replay of an identical (user, type, dedup_key) is a no-op returning None."""
        first = svc.upsert(db, user.id, type="post_failed", dedup_key="k1", title="A")
        second = svc.upsert(db, user.id, type="post_failed", dedup_key="k1", title="B")
        assert first is not None
        assert second is None
        assert len(_rows_for(db, user)) == 1

    def test_dedup_does_not_reset_read_state(self, db: Session, user):
        """A re-scan must never un-read a row the user already dismissed."""
        n = svc.upsert(db, user.id, type="post_failed", dedup_key="k1", title="A")
        svc.mark_read(db, user.id, [n.id])
        db.expire_all()
        read_at_before = db.get(Notification, n.id).read_at
        assert read_at_before is not None

        assert svc.upsert(db, user.id, type="post_failed", dedup_key="k1", title="A") is None
        db.expire_all()
        assert db.get(Notification, n.id).read_at == read_at_before

    def test_null_dedup_key_never_dedups(self, db: Session, user):
        """The partial index excludes NULL, so dedup_key=None always inserts."""
        svc.upsert(db, user.id, type="post_failed", dedup_key=None, title="A")
        svc.upsert(db, user.id, type="post_failed", dedup_key=None, title="B")
        assert len(_rows_for(db, user)) == 2

    def test_dedup_is_scoped_per_type(self, db: Session, user):
        """The index key includes `type`; same dedup_key under two types is two rows."""
        svc.upsert(db, user.id, type="a", dedup_key="same", title="A")
        svc.upsert(db, user.id, type="b", dedup_key="same", title="B")
        assert len(_rows_for(db, user)) == 2

    def test_dedup_is_scoped_per_tenant(self, db: Session, user, second_user):
        """The index key includes `user_id`; the same (type, key) is one row each."""
        a = svc.upsert(db, user.id, type="post_failed", dedup_key="k1", title="A")
        b = svc.upsert(db, second_user.id, type="post_failed", dedup_key="k1", title="B")
        assert a is not None and b is not None
        assert len(_rows_for(db, user)) == 1
        assert len(_rows_for(db, second_user)) == 1

    def test_fanout_failure_is_contained(self, db: Session, user, monkeypatch):
        """The in-app row is authoritative; a broker error must not bubble up."""
        def _boom(*_a, **_kw):
            raise RuntimeError("broker down")

        monkeypatch.setattr("app.tasks.telegram_send.enqueue_notification", _boom)
        n = svc.upsert(db, user.id, type="post_failed", dedup_key="k1", title="A")
        assert n is not None
        db.expire_all()
        assert len(_rows_for(db, user)) == 1

    def test_jsonb_payload_round_trips(self, db: Session, user):
        """nested/None/unicode payloads survive the JSONB column unchanged."""
        data = {"a": None, "n": {"x": [1, 2]}, "s": "é🙂"}
        n = svc.upsert(db, user.id, type="post_failed", dedup_key="k1", title="A", data=data)
        db.expire_all()
        reloaded = db.get(Notification, n.id)
        assert reloaded.data == data


# --------------------------------------------------------------------------- #
# list_for_user / list_recent / count_unread — read paths
# --------------------------------------------------------------------------- #
class TestListForUser:
    def test_pagination_windows(self, db: Session, user):
        """page/size slice the set; `total` is the full count on every page."""
        for i in range(25):
            _notif(db, user, created_at=_BASE - timedelta(minutes=i))

        items, total, _ = svc.list_for_user(db, user.id, page=1, page_size=10)
        assert len(items) == 10 and total == 25
        items, total, _ = svc.list_for_user(db, user.id, page=3, page_size=10)
        assert len(items) == 5 and total == 25
        items, total, _ = svc.list_for_user(db, user.id, page=4, page_size=10)
        assert len(items) == 0 and total == 25

    def test_ordered_newest_first(self, db: Session, user):
        """The list is ordered created_at DESC (the bell shows recent first)."""
        oldest = _notif(db, user, created_at=_BASE - timedelta(hours=2), title="old")
        newest = _notif(db, user, created_at=_BASE, title="new")
        middle = _notif(db, user, created_at=_BASE - timedelta(hours=1), title="mid")
        items, _, _ = svc.list_for_user(db, user.id, page=1, page_size=10)
        assert [n.id for n in items] == [newest.id, middle.id, oldest.id]

    def test_page_and_size_are_clamped(self, db: Session, user):
        """page<1 → 1 (no negative OFFSET), size clamps into [1, 100]."""
        for i in range(5):
            _notif(db, user, created_at=_BASE - timedelta(minutes=i))

        for bad_page in (0, -5):
            items, total, _ = svc.list_for_user(db, user.id, page=bad_page, page_size=10)
            assert total == 5 and len(items) == 5  # behaves as page 1

        # page_size 0 clamps to 1
        items, _, _ = svc.list_for_user(db, user.id, page=1, page_size=0)
        assert len(items) == 1
        # page_size 9999 clamps to 100 (all 5 fit)
        items, _, _ = svc.list_for_user(db, user.id, page=1, page_size=9999)
        assert len(items) == 5

    def test_unread_only_filters_and_reports_global_unread(self, db: Session, user):
        """unread_only filters items+total; unread_count is global, not the page."""
        for _ in range(3):
            _notif(db, user)
        for _ in range(2):
            _notif(db, user, read_at=_BASE)
        items, total, unread_count = svc.list_for_user(
            db, user.id, page=1, page_size=10, unread_only=True
        )
        assert len(items) == 3
        assert total == 3
        assert unread_count == 3

    def test_read_is_tenant_scoped(self, db: Session, user, second_user):
        """One user's list never contains, or counts, another user's rows."""
        for _ in range(3):
            _notif(db, user)
        b_rows = [_notif(db, second_user) for _ in range(2)]

        items, total, _ = svc.list_for_user(db, user.id, page=1, page_size=50)
        b_ids = {n.id for n in b_rows}
        assert total == 3
        assert all(n.id not in b_ids for n in items)


class TestListRecent:
    def test_returns_five_newest_regardless_of_read_state(self, db: Session, user):
        """The bell popup shows the 5 newest, read or not; limit caps the count."""
        rows = [
            _notif(db, user, created_at=_BASE - timedelta(minutes=i), read_at=(_BASE if i < 3 else None))
            for i in range(8)
        ]
        recent = svc.list_recent(db, user.id, limit=5)
        assert [n.id for n in recent] == [n.id for n in rows[:5]]
        assert len(svc.list_recent(db, user.id, limit=1)) == 1


class TestCountUnread:
    def test_zero_for_user_with_no_rows(self, db: Session, user):
        """The `or 0` guard: an empty user counts as int 0, never None."""
        result = svc.count_unread(db, user.id)
        assert result == 0
        assert isinstance(result, int)


# --------------------------------------------------------------------------- #
# mark_read / mark_unread — the ids=None vs ids=[] distinction
# --------------------------------------------------------------------------- #
class TestMarkRead:
    def test_none_marks_all_unread_without_restamping_read_rows(self, db: Session, user):
        """ids=None marks every *unread* row; an already-read row keeps its stamp."""
        for _ in range(3):
            _notif(db, user)
        stamp = datetime(2026, 7, 1, 12, 0, tzinfo=_UTC)
        already = _notif(db, user, read_at=stamp)

        assert svc.mark_read(db, user.id, None) == 3
        db.expire_all()
        assert db.get(Notification, already.id).read_at == stamp

    def test_empty_list_is_an_explicit_noop(self, db: Session, user):
        """ids=[] must NOT collapse into "all": zero rows flip, returns 0."""
        rows = [_notif(db, user) for _ in range(3)]
        assert svc.mark_read(db, user.id, []) == 0
        db.expire_all()
        assert all(db.get(Notification, n.id).read_at is None for n in rows)

    def test_cross_tenant_ids_are_ignored(self, db: Session, user, second_user):
        """User A cannot mark user B's notification read."""
        b_row = _notif(db, second_user)
        assert svc.mark_read(db, user.id, [b_row.id]) == 0
        db.expire_all()
        assert db.get(Notification, b_row.id).read_at is None

    def test_return_value_counts_only_rows_actually_flipped(self, db: Session, user):
        """Passing 5 ids where only 2 are unread returns 2, not 5."""
        unread = [_notif(db, user) for _ in range(2)]
        already = [_notif(db, user, read_at=_BASE) for _ in range(3)]
        ids = [n.id for n in unread + already]
        assert svc.mark_read(db, user.id, ids) == 2


class TestMarkUnread:
    def test_flips_returns_noops_and_is_tenant_scoped(self, db: Session, user, second_user):
        """mark_unread flips read rows / [] is 0 / another tenant's id is 0."""
        read_rows = [_notif(db, user, read_at=_BASE) for _ in range(2)]
        assert svc.mark_unread(db, user.id, [n.id for n in read_rows]) == 2
        db.expire_all()
        assert all(db.get(Notification, n.id).read_at is None for n in read_rows)

        assert svc.mark_unread(db, user.id, []) == 0

        b_read = _notif(db, second_user, read_at=_BASE)
        assert svc.mark_unread(db, user.id, [b_read.id]) == 0
        db.expire_all()
        assert db.get(Notification, b_read.id).read_at == _BASE


# --------------------------------------------------------------------------- #
# delete — the destructive default
# --------------------------------------------------------------------------- #
class TestDelete:
    def test_none_deletes_all_for_user_only(self, db: Session, user, second_user):
        """delete(ids=None) wipes the caller's rows and no one else's."""
        for _ in range(4):
            _notif(db, user)
        for _ in range(2):
            _notif(db, second_user)
        assert svc.delete(db, user.id, None) == 4
        assert len(_rows_for(db, user)) == 0
        assert len(_rows_for(db, second_user)) == 2

    def test_empty_list_deletes_nothing(self, db: Session, user):
        """delete(ids=[]) is the safety valve: 0 deleted, everything survives."""
        rows = [_notif(db, user) for _ in range(4)]
        assert svc.delete(db, user.id, []) == 0
        assert len(_rows_for(db, user)) == len(rows) == 4

    def test_cross_tenant_id_is_ignored(self, db: Session, user, second_user):
        """User A passing user B's id deletes nothing of B's."""
        b_row = _notif(db, second_user)
        assert svc.delete(db, user.id, [b_row.id]) == 0
        assert db.get(Notification, b_row.id) is not None


# --------------------------------------------------------------------------- #
# schema-level guarantee
# --------------------------------------------------------------------------- #
class TestCascade:
    def test_deleting_user_cascades_to_notifications(self, db: Session):
        """The FK's ON DELETE CASCADE removes a user's notifications with them."""
        from app.models.user import User
        from tests.factories import make_user

        u = make_user(db)
        _notif(db, u)
        _notif(db, u)
        assert len(_rows_for(db, u)) == 2

        # Scoped single-row delete (never a whole-table wipe); Postgres cascades to
        # both the notifications and the email-prefs mirror.
        db.query(User).filter(User.id == u.id).delete(synchronize_session=False)
        db.flush()

        assert (
            db.query(Notification).filter(Notification.user_id == u.id).count() == 0
        )
