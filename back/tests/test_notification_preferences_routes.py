"""Integration tests for ``app.api.routes.notification_preferences``.

Base path ``/api/notification-preferences``. Only the ``telegram_enabled`` column is
ours to guard here. The contract that matters: a partial ``PUT`` touches exactly the
fields the client sent (``exclude_unset``) and no others, the row is lazily created with
a real ``unsubscribe_token``, one tenant's ``PUT`` can't move another's row, and the
toggle actually mutes the Telegram fan-out end to end.
"""

from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from app.models.email_notification_preferences import EmailNotificationPreferences
from app.models.email_preference_change import EmailPreferenceChange
from app.models.notification import Notification
from app.services import notifications as svc
from tests.factories import auth_headers, make_user

pytestmark = pytest.mark.integration

BASE = "/api/notification-preferences"
_FLAGS = (
    "onboarding_enabled",
    "digest_enabled",
    "alerts_enabled",
    "product_alerts_enabled",
    "retention_enabled",
    "news_enabled",
    "telegram_enabled",
)


@pytest.fixture(autouse=True)
def enqueue_calls(monkeypatch):
    """Keep ``notifications.upsert``'s fan-out off the real broker (I121 triggers it)."""
    calls: list[tuple] = []
    monkeypatch.setattr(
        "app.tasks.telegram_send.enqueue_notification",
        lambda *a, **kw: calls.append((a, kw)),
    )
    return calls


def _prefs(db, user) -> EmailNotificationPreferences:
    return (
        db.query(EmailNotificationPreferences)
        .filter(EmailNotificationPreferences.user_id == user.id)
        .first()
    )


# --------------------------------------------------------------------------- #
# Auth
# --------------------------------------------------------------------------- #
class TestAuth:
    def test_get_and_put_require_a_token(self, client):
        """Both verbs are behind get_current_active_user."""
        assert client.get(BASE).status_code == 401
        assert client.put(BASE, json={}).status_code == 401


# --------------------------------------------------------------------------- #
# GET — lazy create
# --------------------------------------------------------------------------- #
class TestGet:
    def test_lazy_creates_row_with_all_flags_on(self, client, db):
        """A user with no prefs row gets one (all flags true, token minted)."""
        u = make_user(db, email_prefs=False)
        assert _prefs(db, u) is None

        resp = client.get(BASE, headers=auth_headers(u))
        assert resp.status_code == 200
        body = resp.json()
        assert all(body[flag] is True for flag in _FLAGS)

        row = _prefs(db, u)
        assert row is not None
        assert row.unsubscribe_token

    @pytest.mark.parametrize("sends", [True, False])
    def test_says_whether_the_server_sends_letters(self, client, db, monkeypatch, sends):
        """A server with no mail answers mail_available false, so the email card is hidden."""
        from app.api.routes import notification_preferences as route

        monkeypatch.setattr(type(route.settings), "sends_letters", property(lambda self: sends))
        u = make_user(db)
        assert client.get(BASE, headers=auth_headers(u)).json()["mail_available"] is sends
        resp = client.put(BASE, json={"news_enabled": False}, headers=auth_headers(u))
        assert resp.json()["mail_available"] is sends


# --------------------------------------------------------------------------- #
# PUT — exclude_unset semantics
# --------------------------------------------------------------------------- #
class TestPut:
    def test_partial_update_touches_only_sent_field(self, client, db, user):
        """PUT {telegram_enabled: false} flips that flag and leaves the rest true."""
        resp = client.put(
            BASE, json={"telegram_enabled": False}, headers=auth_headers(user)
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["telegram_enabled"] is False
        assert all(body[flag] is True for flag in _FLAGS if flag != "telegram_enabled")

    def test_omitted_fields_are_not_reset(self, client, db, user):
        """A later PUT that omits `digest_enabled` must not silently re-enable it."""
        first = client.put(
            BASE, json={"digest_enabled": False}, headers=auth_headers(user)
        )
        assert first.json()["digest_enabled"] is False

        second = client.put(
            BASE, json={"telegram_enabled": True}, headers=auth_headers(user)
        )
        assert second.status_code == 200
        assert second.json()["digest_enabled"] is False

    def test_update_is_tenant_scoped(self, client, db, user, second_user):
        """A's PUT never reaches B's row."""
        resp = client.put(
            BASE, json={"telegram_enabled": False}, headers=auth_headers(user)
        )
        assert resp.status_code == 200
        db.expire_all()
        assert _prefs(db, second_user).telegram_enabled is True

    def test_legacy_alert_toggle_updates_the_stream_that_inherited_it(
        self, client, db, user
    ):
        """`alerts_enabled` is the dead pre-split column — no sender reads it.

        A legacy client sending it must still mute real mail, so it translates to
        `product_alerts_enabled` (the same mapping `?type=alerts` gets in the
        unsubscribe route). It must NOT also drag `retention_enabled` down: that
        derived write logged a change for a preference the client never sent.
        """
        resp = client.put(
            BASE, json={"alerts_enabled": False}, headers=auth_headers(user)
        )

        assert resp.status_code == 200
        assert resp.json()["alerts_enabled"] is False
        assert resp.json()["product_alerts_enabled"] is False
        assert resp.json()["retention_enabled"] is True
        changes = (
            db.query(EmailPreferenceChange)
            .filter(EmailPreferenceChange.user_id == user.id)
            .order_by(EmailPreferenceChange.preference)
            .all()
        )
        assert [row.preference for row in changes] == [
            "alerts_enabled",
            "product_alerts_enabled",
        ]
        assert {row.source for row in changes} == {"settings"}

    def test_product_alert_optout_writes_no_phantom_alerts_row(
        self, client, db, user
    ):
        """The reverse coupling is gone: one field sent, one field changed."""
        resp = client.put(
            BASE, json={"product_alerts_enabled": False}, headers=auth_headers(user)
        )

        assert resp.status_code == 200
        assert resp.json()["alerts_enabled"] is True
        assert [
            row.preference
            for row in db.query(EmailPreferenceChange)
            .filter(EmailPreferenceChange.user_id == user.id)
            .all()
        ] == ["product_alerts_enabled"]


# --------------------------------------------------------------------------- #
# End-to-end mute
# --------------------------------------------------------------------------- #
class TestEndToEndMute:
    def test_disabling_telegram_mutes_the_send_task(
        self, client, db: Session, user, monkeypatch
    ):
        """Muting Telegram still writes the in-app row but stops the send.

        The bell notification is authoritative and unconditional; only the Telegram
        mirror obeys the toggle. Patch the dev allowlist open so the task reaches the
        `telegram_enabled` gate rather than short-circuiting at `dev_allowlist`, and spy
        on the send seam to prove zero outbound messages.
        """
        monkeypatch.setattr(
            "app.tasks.telegram_send.should_send_email", lambda *a, **kw: True
        )
        sends: list = []
        monkeypatch.setattr(
            "app.tasks.telegram_send.tg.send_message_sync",
            lambda *a, **kw: sends.append((a, kw)),
        )

        resp = client.put(
            BASE, json={"telegram_enabled": False}, headers=auth_headers(user)
        )
        assert resp.status_code == 200 and resp.json()["telegram_enabled"] is False

        n = svc.upsert(
            db, user.id, type="post_failed", dedup_key="k1", title="Post failed", body="b"
        )
        assert n is not None
        assert (
            db.query(Notification).filter(Notification.user_id == user.id).count() == 1
        )

        from app.tasks.telegram_send import send_telegram_notification

        result = send_telegram_notification.apply(
            args=[str(user.id), "post_failed", "Post failed", "b", None]
        ).get()

        assert result == {"skipped": "telegram_disabled"}
        assert sends == []
