"""``GET /api/home/attention`` — the start page's "needs attention" strip.

Built by ``services/home_dashboard/attention.py``: what it promises is that
every key counts what its row's link opens, that ``connection_id`` scopes the
keys but not the roster, and that the roster rows carry what a reconnect,
paused or import-failed row reads. What each count includes:
``test_home_attention_counts.py``.

Real router, real DB session, rolled back at teardown.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from app.models.x_received_reply import XReceivedReply
from app.services import plan_limits
from app.services.coded_http_error import EMAIL_NOT_VERIFIED
from tests.factories import (
    auth_headers,
    grant_channels,
    make_post,
    make_scheduled_post,
    make_threads_connection,
    make_user,
    make_x_connection,
)
from tests.factories.connections import make_bluesky_connection
from tests.support.assertions import assert_status

ATTENTION = "/api/home/attention"
NOW = datetime.now(timezone.utc)

ROW_FIELDS = {
    "connection_id", "platform", "handle", "display_name", "avatar_url",
    "needs_reconnect", "reconnect_reason", "suspended", "processing_status", "auth_variant",
}


def _get(client, user, **params):
    resp = client.get(ATTENTION, headers=auth_headers(user), params=params or None)
    assert_status(resp, 200)
    return resp.json()


def _keys(body):
    return {item["key"]: item["count"] for item in body["attention"]}


def _failed_answer(db, user, conn, pid: str) -> None:
    """A received reply whose only answer failed to send."""
    db.add(XReceivedReply(
        user_id=user.id, social_connection_id=conn.id, platform_post_id=pid,
        conversation_id="100", parent_post_id="100", parent_kind="post",
        parent_text="my post", root_is_mine=True, author_id="900",
        author_username="fan", author_display_name="Fan", text=f"reply {pid}",
        posted_at=NOW - timedelta(hours=1),
    ))
    db.flush()
    answer = make_post(
        db, user, content=f"answer to {pid}", status="scheduled",
        social_connection_id=conn.id, reply_to_platform_post_id=pid,
    )
    make_scheduled_post(
        db, user, answer, conn, status="failed", scheduled_at=NOW - timedelta(hours=1)
    )


def _seed_every_key(db, user, monkeypatch):
    """Two accounts with a problem of each kind, Threads paused until paid for;
    returns (x, threads, bluesky)."""
    x = make_x_connection(db, user, platform_username="xowner", platform_user_id="x-pid")
    threads = make_threads_connection(
        db, user, platform_username="towner", token_status="revoked"
    )
    bluesky = make_bluesky_connection(db, user, token_status="expired")
    failed = make_post(db, user, content="failed", status="scheduled")
    make_scheduled_post(
        db, user, failed, x, status="failed", scheduled_at=NOW - timedelta(hours=2)
    )
    reminder = make_post(db, user, content="reminder", status="scheduled")
    make_scheduled_post(
        db, user, reminder, threads, mode="reminder", status="reminded",
        scheduled_at=NOW - timedelta(days=3),
    )
    _failed_answer(db, user, x, "r1")
    monkeypatch.setattr(
        plan_limits, "paused_connection_ids", lambda *_a, **_k: {threads.id}
    )
    return x, threads, bluesky


def test_the_unscoped_strip_has_every_key_and_the_rows_say_why(client, db, user, monkeypatch):
    x, threads, bluesky = _seed_every_key(db, user, monkeypatch)

    body = _get(client, user)
    assert _keys(body) == {
        "failed_posts": 1,
        "failed_replies": 1,
        "overdue_reminders": 1,
        "reconnect": 1,
        "suspended_accounts": 1,
    }
    # A channel paused until paid for is on no roster: only its
    # count, which leads to payment.
    rows = {a["connection_id"]: a for a in body["accounts"]}
    assert set(rows) == {str(x.id), str(bluesky.id)}
    assert set(rows[str(x.id)]) == ROW_FIELDS
    assert (rows[str(bluesky.id)]["needs_reconnect"], rows[str(bluesky.id)]["reconnect_reason"]) == (
        True, "expired",
    )
    assert rows[str(x.id)]["needs_reconnect"] is False


def test_connection_id_scopes_the_keys_but_not_the_roster(client, db, user, monkeypatch):
    x, threads, bluesky = _seed_every_key(db, user, monkeypatch)

    on_x = _get(client, user, connection_id=str(x.id))
    on_bluesky = _get(client, user, connection_id=str(bluesky.id))

    assert on_x["scope_connection_id"] == str(x.id)
    assert _keys(on_x) == {"failed_posts": 1, "failed_replies": 1}
    assert _keys(on_bluesky) == {"reconnect": 1}
    # Every usable connection stays on the roster: the front filters rows to the scope.
    for body in (on_x, on_bluesky):
        assert len(body["accounts"]) == 2
    # A paused channel is no scope: 404, like a foreign id.
    resp = client.get(ATTENTION, headers=auth_headers(user), params={"connection_id": str(threads.id)})
    assert_status(resp, 404)


def test_a_foreign_or_unknown_connection_id_is_404(client, db, user, second_user):
    make_x_connection(db, user)
    peer = make_x_connection(db, second_user)

    for bad in (peer.id, uuid.uuid4()):
        resp = client.get(
            ATTENTION, headers=auth_headers(user), params={"connection_id": str(bad)}
        )
        assert_status(resp, 404)


def test_failed_replies_are_per_account_and_feed_one_key(client, db, user):
    grant_channels(db, user)
    a = make_x_connection(db, user, platform_username="alpha", platform_user_id="a-pid")
    b = make_threads_connection(db, user, platform_username="beta")
    _failed_answer(db, user, a, "r1")
    _failed_answer(db, user, a, "r2")
    _failed_answer(db, user, b, "r3")

    body = _get(client, user)

    assert body["failed_replies"] == [
        {"connection_id": str(a.id), "handle": "alpha", "platform": "x", "count": 2},
        {"connection_id": str(b.id), "handle": "beta", "platform": "threads", "count": 1},
    ]
    # One key for all of them; the rows are per account.
    assert _keys(body)["failed_replies"] == 3


def test_nothing_wrong_is_an_empty_strip(client, db, user):
    make_x_connection(db, user)

    body = _get(client, user)

    assert body["attention"] == []
    assert body["failed_replies"] == []
    assert body["scope_connection_id"] is None
    assert len(body["accounts"]) == 1


def test_an_unverified_email_gets_the_coded_401_and_no_email_key(client, db):
    """The "verify your email" row is the front's (from the user); the strip
    answers an unverified user as every active-user route does, with the code
    the front branches on — never an attention key of its own."""
    unverified = make_user(db, is_email_verified=False)
    make_threads_connection(db, unverified, token_status="expired")

    resp = client.get(ATTENTION, headers=auth_headers(unverified))

    assert_status(resp, 401)
    assert resp.json()["code"] == EMAIL_NOT_VERIFIED


def test_an_account_on_a_network_closed_to_the_user_is_not_on_the_strip(client, db, monkeypatch, meta_preview):
    """A Facebook Page kept from a reviewer's access, the user since demoted
    (Facebook put back in preview): no roster row, no "paused by your plan limit" count for
    it — the calendar's channel list drops it too. An app reviewer sees it."""
    for reviewer in (False, True):
        owner = make_user(db, is_email_verified=True, is_app_reviewer=reviewer)
        x = make_x_connection(db, owner)
        page = make_threads_connection(db, owner, platform="facebook", platform_username="old.page")
        if reviewer:
            grant_channels(db, owner)  # both usable: the reviewer's Page is on the roster
        # Else, on a closed network, the Page takes no slot: the free one is X's and
        # nothing is paused — the real count, unpatched.

        body = _get(client, owner)
        roster = {a["connection_id"] for a in body["accounts"]}
        if reviewer:
            assert roster == {str(x.id), str(page.id)}
            assert "suspended_accounts" not in _keys(body)
        else:
            assert roster == {str(x.id)}
            assert "suspended_accounts" not in _keys(body)


def _comment(db, user, conn, pid: str, *, hours: float = 1, mine: bool = True) -> None:
    """A received comment with no answer."""
    db.add(XReceivedReply(
        user_id=user.id, social_connection_id=conn.id, platform_post_id=pid,
        conversation_id="100", parent_post_id="100", parent_kind="post",
        parent_text="my post", root_is_mine=mine, author_id="900",
        author_username="fan", author_display_name="Fan", text=f"comment {pid}",
        posted_at=NOW - timedelta(hours=hours),
    ))
    db.flush()


def test_unanswered_comments_counts_the_last_week_under_the_users_own_posts(client, db, user):
    """The row that opens a chat drafting the replies. Not a comment under
    someone else's post, not one older than 7 days, not one whose answer is queued, and
    not one whose answer failed (that is the `failed_replies` row's)."""
    x = make_x_connection(db, user, platform_username="xowner", platform_user_id="x-pid")
    _comment(db, user, x, "c1")
    _comment(db, user, x, "c2", hours=5)
    _comment(db, user, x, "theirs", mine=False)
    _comment(db, user, x, "old", hours=24 * 8)
    _comment(db, user, x, "queued")
    queued = make_post(db, user, content="on its way", status="scheduled",
                       social_connection_id=x.id, reply_to_platform_post_id="queued")
    make_scheduled_post(db, user, queued, x, status="pending", scheduled_at=NOW + timedelta(minutes=5))
    _failed_answer(db, user, x, "failed")

    body = _get(client, user)

    assert _keys(body)["unanswered_comments"] == 2 and _keys(body)["failed_replies"] == 1
    assert body["unanswered_comments"] == [
        {"connection_id": str(x.id), "handle": "xowner", "platform": "x", "count": 2}
    ]
