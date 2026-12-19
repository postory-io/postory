"""A YouTube channel is never named in what Disconnect does not clear.

Privacy §14k: Disconnect deletes the channel's details and video links. The bell
rows (and their Telegram mirror) and the letters outlive it, so for a
``limited_use`` network they carry no handle and no video link: "your YouTube
channel" stands where the handle would go. X keeps its handle and permalink.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.models.notification import Notification
from app.services.publish import approval_notify, notify
from app.services import publish_failure_alert as alert
from tests.factories import make_connection, make_post, make_x_connection

pytestmark = pytest.mark.db

HANDLE = "SecretChannelHandle"
YT_URL = "https://www.youtube.com/watch?v=VIDEO123abc"
X_URL = "https://x.com/tester/status/x1"


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    """No Telegram fan-out, no first-publish letter task: both recorded."""
    sent: dict = {"letters": []}
    monkeypatch.setattr("app.tasks.telegram_send.enqueue_notification", lambda *a, **k: None)
    monkeypatch.setattr(
        "app.tasks.mcp_emails.send_first_agent_publish_email.delay",
        lambda *a, **k: sent["letters"].append(k),
    )
    monkeypatch.setattr(alert, "_email_fallback", lambda db, user_id, ctx: sent["letters"].append(ctx))
    return sent


def _yt(db, user):
    return make_connection(db, user, platform="youtube", platform_user_id="UC123", platform_username=HANDLE)


def _row(db, user, type_: str) -> Notification:
    db.expire_all()
    (row,) = db.query(Notification).filter(Notification.user_id == user.id, Notification.type == type_).all()
    return row


def _clean(row: Notification, *also) -> None:
    text = repr((row.title, row.body, row.data, *also))
    assert HANDLE not in text and "youtube.com" not in text and "VIDEO123" not in text


def test_mcp_publish_for_youtube_names_no_channel_and_links_no_video(db, test_user, quiet):
    conn = _yt(db, test_user)
    post = make_post(db, test_user, content="hi", social_connection_id=conn.id)
    db.commit()

    notify.notify_mcp_publish(db, user_id=test_user.id, post_id=post.id, dedup_key=uuid.uuid4(),
                              grant_id=uuid.uuid4(), handle=HANDLE, permalink=YT_URL, connection_id=conn.id)

    row = _row(db, test_user, notify.TYPE_PUBLISHED)
    assert row.title == "An AI app published to your YouTube channel"
    assert "external_url" not in row.data and row.data["i18n"]["params"]["handle"] is None
    _clean(row, quiet["letters"])
    assert quiet["letters"] and quiet["letters"][0]["handle"] is None


def test_mcp_publish_for_x_keeps_handle_and_permalink(db, test_user, quiet):
    conn = make_x_connection(db, test_user, platform_username="tester")
    post = make_post(db, test_user, content="hi", social_connection_id=conn.id)
    db.commit()

    notify.notify_mcp_publish(db, user_id=test_user.id, post_id=post.id, dedup_key=uuid.uuid4(),
                              grant_id=uuid.uuid4(), handle="tester", permalink=X_URL, connection_id=conn.id)

    row = _row(db, test_user, notify.TYPE_PUBLISHED)
    assert row.title == "An AI app published to @tester"
    assert row.data["external_url"] == X_URL and row.data["i18n"]["params"]["handle"] == "tester"
    assert quiet["letters"][0]["handle"] == "tester"


def test_schedule_skipped_for_youtube_names_no_channel(db, test_user):
    conn = _yt(db, test_user)
    post = make_post(db, test_user, content="hi", social_connection_id=conn.id)
    db.commit()

    notify.notify_mcp_schedule_skipped(db, user_id=test_user.id, post_id=post.id, dedup_key=uuid.uuid4(),
                                       grant_id=None, handle=HANDLE, connection_id=conn.id)

    row = _row(db, test_user, notify.TYPE_SCHEDULE_SKIPPED)
    assert row.title == "A scheduled AI-app post to your YouTube channel was not published"
    _clean(row)


def test_publish_failure_for_youtube_names_no_channel_in_row_or_letter(db, test_user, quiet):
    conn = _yt(db, test_user)
    post = make_post(db, test_user, content="hi", social_connection_id=conn.id)
    db.commit()

    alert.notify_publish_failure(db, user_id=test_user.id, post_id=post.id, connection=conn, platform="youtube",
                                 failure_code="retries_exhausted", dedup_key="yt-fail")

    row = _row(db, test_user, "post_failed")
    assert row.title == "Your post to YouTube didn't publish"
    assert row.data["social_connection_username"] is None
    _clean(row, quiet["letters"])


def test_publish_failure_for_x_keeps_its_handle(db, test_user, quiet):
    conn = make_x_connection(db, test_user, platform_username="tester")
    post = make_post(db, test_user, content="hi", social_connection_id=conn.id)
    db.commit()

    alert.notify_publish_failure(db, user_id=test_user.id, post_id=post.id, connection=conn, platform="x",
                                 failure_code="retries_exhausted", dedup_key="x-fail")

    row = _row(db, test_user, "post_failed")
    assert row.title == "Your post to @tester (X) didn't publish"
    assert row.data["social_connection_username"] == "tester" and quiet["letters"][0]["handle"] == "tester"


def test_dead_connection_deliveries_for_youtube_name_no_channel(db, test_user, quiet):
    conn = _yt(db, test_user)
    db.commit()

    alert.notify_dead_connection_deliveries(db, user_id=test_user.id, connection=conn, count=2, day="2026-11-26")

    row = _row(db, test_user, "post_failed")
    assert row.title == "YouTube needs reconnecting"
    _clean(row, quiet["letters"])


def test_connection_auth_for_youtube_names_no_channel(db, test_user, monkeypatch):
    from app.tasks import connection_auth_alerts as auth

    class _Lock:
        def execute(self, *a, **k):
            return SimpleNamespace(scalar_one=lambda: True)

        def close(self):
            pass

    letters: list = []
    monkeypatch.setattr(auth.engine, "connect", lambda: _Lock())
    monkeypatch.setattr(auth, "telegram_channel_open", lambda *a, **k: False)
    monkeypatch.setattr(auth, "send_event_campaign_sync", lambda db, user, key, ctx, **k: letters.append(ctx) or True)
    conn = _yt(db, test_user)
    db.commit()

    assert auth.notify_connection_auth_episode(db, test_user, conn) is True

    row = _row(db, test_user, auth.NOTIFICATION_TYPE)
    assert row.body.startswith("Postory can no longer access your YouTube channel.")
    assert row.data["handle"] is None and row.data["i18n"]["params"]["handle"] is None
    _clean(row, letters)
    assert letters[0]["handle"] == "your YouTube channel" and letters[0]["handle_prefix"] == ""


def _telegram_texts(db, user, monkeypatch) -> list[str]:
    """Run the real Telegram sender on each bell mirror; only the Bot API call is
    swapped, so its connection re-read and the formatter both run."""
    from app.models.telegram_connection import TelegramConnection
    from app.tasks import telegram_send

    db.add(TelegramConnection(user_id=user.id, chat_id=4242, tg_user_id=4242))
    db.commit()
    texts: list[str] = []
    monkeypatch.setattr(telegram_send, "should_send_email", lambda email: True)
    monkeypatch.setattr(telegram_send.tg, "send_message_sync",
                        lambda chat, text: texts.append(text) or telegram_send.tg.SendOk())
    monkeypatch.setattr(telegram_send, "enqueue_notification",
                        lambda *args: telegram_send.send_telegram_notification.apply(args=list(args)))
    return texts


def test_connection_auth_telegram_text_names_no_channel(db, test_user, monkeypatch):
    """The row holds only the connection id, so the sender re-reads the connection
    — whose ``platform_username`` ``forget_revoked`` leaves in place."""
    from app.tasks import connection_auth_alerts as auth

    class _Lock:
        def execute(self, *a, **k):
            return SimpleNamespace(scalar_one=lambda: True)

        def close(self):
            pass

    monkeypatch.setattr(auth.engine, "connect", lambda: _Lock())
    monkeypatch.setattr(auth, "telegram_channel_open", lambda *a, **k: True)
    monkeypatch.setattr(auth, "send_event_campaign_sync", lambda *a, **k: pytest.fail("no letter"))
    texts = _telegram_texts(db, test_user, monkeypatch)
    conn = _yt(db, test_user)
    db.commit()

    assert auth.notify_connection_auth_episode(db, test_user, conn) is False

    (text,) = texts
    assert text.startswith("🔗 YouTube\n")
    assert "your YouTube channel" in text and HANDLE not in text and "youtube.com" not in text


def test_publish_failure_telegram_text_heads_youtube_by_name(db, test_user, quiet, monkeypatch):
    texts = _telegram_texts(db, test_user, monkeypatch)
    conn = _yt(db, test_user)
    post = make_post(db, test_user, content="hi", social_connection_id=conn.id)
    db.commit()

    alert.notify_publish_failure(db, user_id=test_user.id, post_id=post.id, connection=conn, platform="youtube",
                                 failure_code="retries_exhausted", dedup_key="yt-fail-tg")

    (text,) = texts
    assert text.startswith("🔗 YouTube\n") and HANDLE not in text


def test_telegram_text_drops_a_youtube_handle_the_row_still_holds():
    from app.tasks.telegram_message import _format_message

    text = _format_message("t", "b", "post_failed",
                           {"social_connection_platform": "youtube", "social_connection_username": HANDLE})
    assert text.startswith("🔗 YouTube\n") and HANDLE not in text
    x = _format_message("t", "b", "post_failed",
                        {"social_connection_platform": "x", "social_connection_username": "tester"})
    assert "@tester</a> (X)" in x


def test_approval_pending_for_youtube_names_no_channel(db, test_user):
    record = {"user_id": str(test_user.id), "grant_id": None, "kind": "publish", "post_id": str(uuid.uuid4()),
              "connection_id": str(uuid.uuid4()),
              "preview": {"account": {"handle": HANDLE, "platform": "youtube"}}}

    approval_notify.notify_approval_pending(db, proposal_id="p-yt", record=record)

    row = _row(db, test_user, approval_notify.TYPE_APPROVAL_PENDING)
    assert row.data["social_connection_username"] is None and "your account" in row.body
    _clean(row)


# ─── a grant Google ended ───────────────────────────────────


@pytest.fixture()
def letters(monkeypatch):
    from app.tasks import connection_auth_alerts as auth

    lock = SimpleNamespace(execute=lambda *a: SimpleNamespace(scalar_one=lambda: True), close=lambda: None)
    monkeypatch.setattr(auth.engine, "connect", lambda: lock, raising=False)
    sent: list = []
    monkeypatch.setattr(auth, "send_event_campaign_sync", lambda db, user, key, ctx, **k: sent.append((ctx, k)) or True)
    return sent


@pytest.mark.parametrize("status", ["revoked", "expired"])
def test_a_dead_channels_notice_says_what_happens_to_it(db, test_user, letters, status):
    """Revoked at Google: the channel goes within hours, and the notice says so before
    and after it did. Any other dead token waits for its reconnect, as it always said."""
    from app.tasks.connection_auth_alerts import notify_connection_auth_episode

    conn = _yt(db, test_user)
    conn.token_status = status
    test_user.is_email_verified = True
    db.commit()
    assert notify_connection_auth_episode(db, test_user, conn) is True
    notify_connection_auth_episode(db, test_user, conn)

    row = _row(db, test_user, "auto_run_issue")  # one row, however often it is told
    ((ctx, kwargs), _again) = letters
    assert _again[1] == kwargs  # one letter: the same dedup id
    _clean(row, letters)
    if status == "revoked":
        assert row.title == "YouTube channel removed"
        assert "removed at Google" in row.body and "go to Drafts" in row.body and "Connect it again" in row.body
        assert row.data["i18n"] == {"key": "connection_removed", "params": {"platform": "YouTube"}}
        assert row.data["cta"] == ctx["cta_url"] == "/settings/channels" and ctx["removed"] is True
        assert ctx["subject"] == "Postory lost access to your YouTube channel"
    else:
        assert "subject" not in ctx and "preheader" not in ctx
        assert row.title == "Reconnect YouTube account" and row.data["cta"] == "/accounts"
        assert row.data["i18n"]["key"] == "connection_auth" and ctx["removed"] is False


def test_a_revoke_after_an_expiry_is_told_again(db, test_user, letters):
    """The user heard "reconnect"; the removal is new to them."""
    from app.tasks.connection_auth_alerts import notify_connection_auth_episode

    conn = _yt(db, test_user)
    test_user.is_email_verified = True
    for status in ("expired", "revoked"):
        conn.token_status = status
        db.commit()
        notify_connection_auth_episode(db, test_user, conn)
    assert letters[0][1]["dedup_id"] != letters[1][1]["dedup_id"]

