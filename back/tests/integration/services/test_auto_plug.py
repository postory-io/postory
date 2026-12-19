"""Auto-plug: runs start once per delivery, check on schedule,
fire their actions exactly once, settle, and a post's save is validated.

The network is stubbed at ``plugs.fire`` (the like read, the reply, the
repost) and the reply pace at ``reply_pacing.reply_send_floor``; everything
else — the rows, the claim, the lease, the notification — is real.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.models.notification import Notification
from app.models.post_plug_run import (
    ACTION_DONE, ACTION_FAILED, ACTION_NONE, ACTION_PENDING, ACTION_SENDING, ACTION_UNKNOWN,
    CANCELED, FAILED, FIRED, FIRING, NOT_REACHED, WATCHING, PostPlugRun,
)
from app.services.plugs import check, codes, fire, runs
from tests.factories import (
    auth_headers,
    make_bluesky_connection,
    make_linkedin_connection,
    make_post,
    make_publish_task,
    make_scheduled_post,
    make_x_connection,
)

pytestmark = pytest.mark.integration


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _plugged(db, user, conn, *, likes=10, reply="Thanks, more here", repost=True, **kw):
    return make_post(
        db, user, status="archived", social_connection_id=conn.id,
        plug_min_likes=likes, plug_window_minutes=60, plug_reply=reply, plug_repost=repost, **kw,
    )


def _published_row(db, user, post, conn, *, at=None):
    return make_scheduled_post(
        db, user, post, conn, status="published", platform_post_id="111",
        platform_post_ids=["111"], published_part_count=1, published_at=at or _now(),
    )


def _run(db, row) -> PostPlugRun:
    runs.start_for_delivery(db, row)
    db.commit()
    return db.query(PostPlugRun).filter(
        (PostPlugRun.scheduled_post_id == row.id) | (PostPlugRun.publish_task_id == row.id)
    ).one()


def _turn(db, run, *, now=None):
    """Make the run due and give it one claimed turn."""
    run.next_check_at = (now or _now()) - timedelta(seconds=1)
    db.commit()
    token, ids = check.claim_due(db)
    assert run.id in ids
    asyncio.run(check.process(db, run.id, token))
    db.refresh(run)
    return run


class _Net:
    """The stubbed network: likes to answer, sends recorded."""

    def __init__(self, monkeypatch, likes=0):
        self.likes = likes
        self.read_error = None
        self.reply_errors: list = []
        self.repost_errors: list = []
        self.replies: list = []
        self.reposts: list = []
        self.floor = None

        async def read(db, connection, platform, root):
            if self.read_error:
                raise self.read_error
            return self.likes, "cid-1"

        async def reply(db, **kw):
            # The action is already committed as sending before the call.
            run = db.query(PostPlugRun).filter(PostPlugRun.root_post_id == kw["root_post_id"]).one()
            assert run.reply_status == ACTION_SENDING
            self.replies.append(kw)
            if self.reply_errors:
                raise self.reply_errors.pop(0)
            return "r-1", "https://x.com/u/status/r-1"

        async def repost(db, connection, **kw):
            self.reposts.append(kw)
            if self.repost_errors:
                raise self.repost_errors.pop(0)
            return "rp-1"

        monkeypatch.setattr(fire, "read_likes", read)
        monkeypatch.setattr(fire, "send_reply", reply)
        monkeypatch.setattr(fire, "send_repost", repost)
        monkeypatch.setattr(
            "app.services.publish.reply_pacing.reply_send_floor", lambda db, conn, at, **kw: self.floor,
        )


# --- creation ---------------------------------------------------------------


def test_run_starts_once_per_scheduled_delivery(db, user):
    conn = make_x_connection(db, user)
    post = _plugged(db, user, conn)
    row = _published_row(db, user, post, conn)
    run = _run(db, row)
    runs.start_for_delivery(db, row)  # a re-finalised delivery
    db.commit()
    assert db.query(PostPlugRun).filter(PostPlugRun.post_id == post.id).count() == 1
    assert run.status == WATCHING and run.root_post_id == "111" and run.platform == "x"
    assert run.deadline_at - run.started_at == timedelta(minutes=60)
    assert run.next_check_at - run.started_at == timedelta(minutes=5)


def test_run_starts_once_per_direct_delivery(db, user):
    conn = make_x_connection(db, user)
    post = _plugged(db, user, conn)
    task = make_publish_task(
        db, user, status="success", post=post, connection=conn,
        platform_post_id="222", completed_at=_now(),
    )
    _run(db, task)
    runs.start_for_delivery(db, task)
    db.commit()
    assert db.query(PostPlugRun).filter(PostPlugRun.publish_task_id == task.id).count() == 1


def test_no_run_without_plug_on_ghost_reply_or_linkedin(db, user):
    x = make_x_connection(db, user)
    plain = make_post(db, user, status="archived", social_connection_id=x.id)
    reply_post = _plugged(db, user, x, reply_to_platform_post_id="999")
    li = make_linkedin_connection(db, user)
    li_post = _plugged(db, user, li)
    for post, conn in ((plain, x), (reply_post, x), (li_post, li)):
        runs.start_for_delivery(db, _published_row(db, user, post, conn))
    db.commit()
    assert db.query(PostPlugRun).count() == 0


def test_publisher_outcome_starts_the_run(db, user):
    from app.tasks.publisher.outcomes import commit_scheduled_outcome

    conn = make_x_connection(db, user)
    post = _plugged(db, user, conn)
    row = _published_row(db, user, post, conn)
    commit_scheduled_outcome(db, row, success=True)
    assert db.query(PostPlugRun).filter(PostPlugRun.scheduled_post_id == row.id).count() == 1


# --- checks -----------------------------------------------------------------


def test_below_threshold_schedules_next_check_then_not_reached(db, user, monkeypatch):
    net = _Net(monkeypatch, likes=3)
    conn = make_x_connection(db, user)
    post = _plugged(db, user, conn)
    run = _run(db, _published_row(db, user, post, conn, at=_now() - timedelta(minutes=30)))
    run = _turn(db, run)
    assert run.status == WATCHING and run.last_likes == 3 and run.checks == 1
    gap = run.next_check_at - _now()
    assert timedelta(minutes=14) < gap <= timedelta(minutes=15, seconds=5)  # elapsed / 2
    run.started_at = _now() - timedelta(minutes=61)  # the window has ended
    run = _turn(db, run)
    assert run.status == NOT_REACHED and run.next_check_at is None
    assert net.replies == [] and db.query(Notification).count() == 0


def test_threshold_fires_reply_then_repost_once(db, user, monkeypatch):
    net = _Net(monkeypatch, likes=12)
    conn = make_x_connection(db, user)
    post = _plugged(db, user, conn)
    run = _turn(db, _run(db, _published_row(db, user, post, conn)))
    assert run.status == FIRED
    assert (run.reply_status, run.repost_status) == (ACTION_DONE, ACTION_DONE)
    assert run.likes_at_fire == 12 and run.reply_url.endswith("r-1") and run.repost_platform_id == "rp-1"
    assert net.replies[0]["text"] == "Thanks, more here" and net.replies[0]["root_post_id"] == "111"
    assert net.reposts == [{"platform": "x", "root_post_id": "111", "cid": "cid-1"}]
    assert run.claimed_at is None
    # A fired run is never claimed again.
    run.next_check_at = _now() - timedelta(minutes=1)
    db.commit()
    assert run.id not in check.claim_due(db)[1]


def test_removed_plug_cancels_on_next_check(db, user, monkeypatch):
    _Net(monkeypatch, likes=50)
    conn = make_x_connection(db, user)
    post = _plugged(db, user, conn)
    run = _run(db, _published_row(db, user, post, conn))
    post.plug_min_likes = None
    db.commit()
    run = _turn(db, run)
    assert run.status == CANCELED and run.error_code == codes.PLUG_REMOVED


def test_post_gone_cancels(db, user, monkeypatch):
    net = _Net(monkeypatch)
    net.read_error = codes.ReadFailed(codes.READ_GONE, "404")
    conn = make_x_connection(db, user)
    run = _turn(db, _run(db, _published_row(db, user, _plugged(db, user, conn), conn)))
    assert run.status == CANCELED and run.error_code == codes.POST_GONE


def test_revoked_grant_keeps_trying_then_fails_at_deadline(db, user, monkeypatch):
    net = _Net(monkeypatch)
    net.read_error = codes.ReadFailed(codes.READ_AUTH, "401")
    conn = make_x_connection(db, user)
    post = _plugged(db, user, conn)
    run = _turn(db, _run(db, _published_row(db, user, post, conn)))
    assert run.status == WATCHING and run.error_code == codes.AUTH and run.next_check_at is not None
    run.started_at = _now() - timedelta(minutes=125)  # past deadline and its grace
    run = _turn(db, run)
    assert run.status == FAILED and run.error_code == codes.AUTH
    (note,) = db.query(Notification).filter(Notification.user_id == user.id).all()
    assert note.dedup_key == f"auto_plug:{run.id}" and "Auto-plug failed" in note.title


def test_transient_read_counts_and_keeps_schedule(db, user, monkeypatch):
    net = _Net(monkeypatch)
    net.read_error = codes.ReadFailed(codes.READ_TRANSIENT, "502")
    conn = make_x_connection(db, user)
    run = _turn(db, _run(db, _published_row(db, user, _plugged(db, user, conn), conn)))
    assert run.status == WATCHING and run.checks == 1 and run.error_code is None


# --- exactly once -----------------------------------------------------------


def test_sending_found_after_lease_expiry_becomes_unknown_never_resent(db, user, monkeypatch):
    net = _Net(monkeypatch, likes=12)
    conn = make_x_connection(db, user)
    run = _run(db, _published_row(db, user, _plugged(db, user, conn, repost=False), conn))
    # A worker set the reply sending, committed, and died.
    run.status, run.reply_status, run.repost_status = FIRING, ACTION_SENDING, ACTION_NONE
    run.reply_sent_at = _now() - timedelta(minutes=5)
    run.claimed_at = _now() - check.LEASE - timedelta(seconds=1)
    run.next_check_at = _now() - timedelta(minutes=1)
    db.commit()
    token, ids = check.claim_due(db)
    assert run.id in ids
    asyncio.run(check.process(db, run.id, token))
    db.refresh(run)
    assert net.replies == []
    assert run.reply_status == ACTION_UNKNOWN and run.status == FAILED
    assert run.error_code == codes.UNCONFIRMED
    assert db.query(Notification).filter(Notification.user_id == user.id).count() == 1


def test_live_lease_is_not_claimed(db, user):
    conn = make_x_connection(db, user)
    run = _run(db, _published_row(db, user, _plugged(db, user, conn), conn))
    run.claimed_at = _now() - timedelta(seconds=30)
    run.next_check_at = _now() - timedelta(minutes=1)
    db.commit()
    assert run.id not in check.claim_due(db)[1]


def test_stale_claim_writes_nothing(db, user, monkeypatch):
    _Net(monkeypatch, likes=12)
    conn = make_x_connection(db, user)
    run = _run(db, _published_row(db, user, _plugged(db, user, conn), conn))
    run.next_check_at = _now() - timedelta(minutes=1)
    db.commit()
    token, _ = check.claim_due(db)
    run.claimed_at = token + timedelta(seconds=1)  # another worker took it over
    db.commit()
    asyncio.run(check.process(db, run.id, token))
    db.refresh(run)
    assert run.status == WATCHING and run.checks == 0


def test_429_retries_then_fails_after_three_attempts(db, user, monkeypatch):
    net = _Net(monkeypatch, likes=12)
    rate = codes.ActionFailed(codes.RATE_LIMITED, "429", retryable=True)
    net.reply_errors = [rate, rate, rate]
    conn = make_x_connection(db, user)
    run = _run(db, _published_row(db, user, _plugged(db, user, conn, repost=False), conn))
    run = _turn(db, run)
    assert run.status == FIRING and run.reply_status == ACTION_PENDING and run.reply_attempts == 1
    assert run.reply_sent_at is None and run.next_check_at > _now()
    run = _turn(db, run)
    assert run.reply_status == ACTION_PENDING and run.reply_attempts == 2
    run = _turn(db, run)
    assert run.reply_attempts == 3 and run.reply_status == ACTION_FAILED
    assert run.status == FAILED and run.error_code == codes.RATE_LIMITED
    assert len(net.replies) == 3


def test_refused_reply_fails_and_repost_still_goes(db, user, monkeypatch):
    net = _Net(monkeypatch, likes=12)
    net.reply_errors = [codes.ActionFailed(codes.REFUSED, "403 duplicate")]
    conn = make_x_connection(db, user)
    run = _turn(db, _run(db, _published_row(db, user, _plugged(db, user, conn), conn)))
    assert (run.reply_status, run.repost_status) == (ACTION_FAILED, ACTION_DONE)
    assert run.status == FAILED and run.error_code == codes.REFUSED and len(net.replies) == 1


def test_unconfirmed_reply_is_unknown(db, user, monkeypatch):
    net = _Net(monkeypatch, likes=12)
    net.reply_errors = [codes.ActionFailed(codes.UNCONFIRMED, "ReadTimeout")]
    conn = make_x_connection(db, user)
    run = _turn(db, _run(db, _published_row(db, user, _plugged(db, user, conn, repost=False), conn)))
    assert run.reply_status == ACTION_UNKNOWN and run.status == FAILED and len(net.replies) == 1


def test_reply_pace_floor_defers_without_failing(db, user, monkeypatch):
    net = _Net(monkeypatch, likes=12)
    net.floor = _now() + timedelta(seconds=45)
    conn = make_x_connection(db, user)
    run = _turn(db, _run(db, _published_row(db, user, _plugged(db, user, conn, repost=False), conn)))
    assert run.status == FIRING and run.reply_status == ACTION_PENDING and net.replies == []
    assert run.next_check_at == net.floor
    net.floor = None
    run = _turn(db, run)
    assert run.status == FIRED


def test_fired_plug_reply_counts_on_reply_budget(db, user, monkeypatch):
    from app.services.publish.pacing import account_delivery_instants

    _Net(monkeypatch, likes=12)
    conn = make_x_connection(db, user)
    post = _plugged(db, user, conn, repost=False)
    run = _turn(db, _run(db, _published_row(db, user, post, conn)))
    assert run.status == FIRED
    instants = account_delivery_instants(db, conn.id, _now() - timedelta(hours=1), _now())
    plug = [i for i in instants if i.is_reply]
    assert len(plug) == 1 and plug[0].post_id == post.id and plug[0].text == "thanks, more here"


def test_run_summary_is_not_deleted_while_its_post_is_live(db, user):
    conn = make_x_connection(db, user)
    post = _plugged(db, user, conn)
    _run(db, _published_row(db, user, post, conn))
    (summary,) = runs.load_run_summaries(db, [post])[post.id]
    assert summary["deleted"] is False


def test_delete_from_platform_cancels_watching_run(db, user):
    conn = make_x_connection(db, user)
    row = _published_row(db, user, _plugged(db, user, conn), conn)
    run = _run(db, row)
    assert runs.cancel_for_delivery(db, row.id, codes.DELETED) == 1
    db.refresh(run)
    assert run.status == CANCELED and run.error_code == codes.DELETED


def _delete_from_platform(client, user, post, conn):
    return client.post(
        f"/api/posts/{post.id}/delete-from-platform",
        json={"connection_ids": [str(conn.id)]}, headers=auth_headers(user),
    )


def test_delete_from_platform_takes_the_plug_reply_first(client, db, user, mock_http):
    import httpx

    from app.models.platform_deletion import PlatformDeletion

    conn = make_x_connection(db, user)
    post = _plugged(db, user, conn)
    row = _published_row(db, user, post, conn)
    run = _run(db, row)
    run.status, run.reply_status, run.reply_platform_post_id = FIRED, ACTION_DONE, "222"
    run.repost_status, run.repost_platform_id = ACTION_DONE, "111"  # X: the retweet goes with its source
    db.commit()
    calls: list[str] = []

    def _ok(request):
        calls.append(request.url.path.rsplit("/", 1)[-1])
        return httpx.Response(200, json={"data": {"deleted": True}})

    for pid in ("111", "222"):
        mock_http.delete(f"https://api.x.com/2/tweets/{pid}").mock(side_effect=_ok)

    listed = client.get(f"/api/posts/{post.id}/platform-deletions", headers=auth_headers(user))
    assert listed.status_code == 200, listed.text
    assert listed.json()["deliveries"][0]["parts_total"] == 2  # the dialog counts the reply

    (item,) = _delete_from_platform(client, user, post, conn).json()["deliveries"]

    assert calls == ["222", "111"]  # the reply goes before its parent
    assert (item["status"], item["parts_total"], item["parts_deleted"]) == ("deleted", 2, 2)
    records = {r.platform_post_id: r for r in db.query(PlatformDeletion).filter(PlatformDeletion.delivery_id == row.id)}
    assert {pid: (r.status, r.part_index) for pid, r in records.items()} == {"111": ("deleted", 0), "222": ("deleted", 1)}
    db.refresh(run)
    assert run.status == FIRED  # settled runs stay as they were
    # The post payload says its delivery is gone, so the chip hides; the run's status is kept.
    (summary,) = runs.load_run_summaries(db, [post])[post.id]
    assert summary["deleted"] is True and summary["status"] == FIRED


def test_failed_plug_reply_delete_shows_and_keeps_the_post(client, db, user, mock_http):
    import httpx

    conn = make_x_connection(db, user)
    post = _plugged(db, user, conn, repost=False)
    row = _published_row(db, user, post, conn)
    run = _run(db, row)
    run.status, run.reply_status, run.reply_platform_post_id = FIRED, ACTION_UNKNOWN, "333"
    db.commit()
    mock_http.delete("https://api.x.com/2/tweets/333").mock(return_value=httpx.Response(503, text="down"))
    root = mock_http.delete("https://api.x.com/2/tweets/111").mock(return_value=httpx.Response(200, json={"data": {"deleted": True}}))

    (item,) = _delete_from_platform(client, user, post, conn).json()["deliveries"]

    assert (item["status"], item["parts_deleted"], item["failure_code"]) == ("partly_deleted", 0, "platform_error")
    assert not root.called


def test_delete_from_bluesky_takes_the_repost_record(client, db, user, monkeypatch):
    conn = make_bluesky_connection(db, user)
    did = conn.platform_user_id
    root, reply, repost = (f"at://{did}/app.bsky.feed.post/3kroot", f"at://{did}/app.bsky.feed.post/3kplug",
                           f"at://{did}/app.bsky.feed.repost/3krepost")
    post = _plugged(db, user, conn)
    row = make_scheduled_post(
        db, user, post, conn, status="published", platform_post_id=root,
        platform_post_ids=[root], published_part_count=1, published_at=_now(),
    )
    run = _run(db, row)
    run.status, run.reply_status, run.reply_platform_post_id = FIRED, ACTION_DONE, reply
    run.repost_status, run.repost_platform_id = ACTION_DONE, repost
    db.commit()
    sent: list[dict] = []

    async def _fake_pds(connection, db_, method, path, *, body=None, **kw):
        sent.append(body)
        return {}

    async def _fresh(connection, db_, **kw):
        return True

    monkeypatch.setattr("app.services.bluesky.delete._pds_req", _fake_pds)
    monkeypatch.setattr("app.services.token_refresh.ensure_bluesky_token_fresh", _fresh)

    (item,) = _delete_from_platform(client, user, post, conn).json()["deliveries"]

    assert item["status"] == "deleted"
    assert [(b["collection"], b["rkey"]) for b in sent] == [
        ("app.bsky.feed.repost", "3krepost"),
        ("app.bsky.feed.post", "3kplug"),
        ("app.bsky.feed.post", "3kroot"),
        ("app.bsky.feed.threadgate", "3kroot"),
        ("app.bsky.feed.postgate", "3kroot"),
    ]


# --- like reads never change the connection ---------------------------------


@pytest.fixture
def fresh_tokens(monkeypatch):
    async def _fresh(connection, db_, **kw):
        return True

    monkeypatch.setattr("app.services.token_refresh.ensure_x_token_fresh", _fresh)
    monkeypatch.setattr("app.services.token_refresh.ensure_threads_token_fresh", _fresh)


def _x_read(db, conn, tweet_id="777"):
    from app.services.plugs import x_api

    with pytest.raises(codes.ReadFailed) as caught:
        asyncio.run(x_api.read_likes(db, conn, tweet_id))
    db.refresh(conn)
    return caught.value.outcome


def test_x_read_401_keeps_the_connection(db, user, mock_http, fresh_tokens):
    import httpx

    conn = make_x_connection(db, user)
    mock_http.get("https://api.x.com/2/tweets/777").mock(return_value=httpx.Response(401, json={"title": "Unauthorized"}))
    assert _x_read(db, conn) == codes.READ_AUTH
    assert conn.token_status == "valid"


@pytest.mark.parametrize("status, problem", [
    # What X answered 11-21 for a tweet deleted on x.com, with a fresh token.
    (200, "https://api.x.com/2/problems/resource-not-found"),
    (200, "https://api.twitter.com/2/problems/resource-not-found"),
    (401, "https://api.x.com/2/problems/not-authorized-for-resource"),
])
def test_x_read_of_a_gone_tweet_is_gone_and_keeps_the_connection(db, user, mock_http, fresh_tokens, status, problem):
    import httpx

    conn = make_x_connection(db, user)
    body = {"errors": [{"type": problem, "title": "Not Found Error", "resource_type": "tweet", "value": "777"}]}
    mock_http.get("https://api.x.com/2/tweets/777").mock(return_value=httpx.Response(status, json=body))
    assert _x_read(db, conn) == codes.READ_GONE
    assert conn.token_status == "valid"


def test_threads_read_token_error_keeps_the_connection(db, user, mock_http, fresh_tokens):
    import httpx

    from app.services.plugs import threads_api
    from tests.factories import make_threads_connection

    conn = make_threads_connection(db, user)
    mock_http.get("https://graph.threads.net/v1.0/888/insights").mock(
        return_value=httpx.Response(400, json={"error": {"code": 190, "message": "token"}}))
    with pytest.raises(codes.ReadFailed) as caught:
        asyncio.run(threads_api.read_likes(db, conn, "888"))
    db.refresh(conn)
    assert caught.value.outcome == codes.READ_AUTH and conn.token_status == "valid"


# --- save validation (the web routes) ----------------------------------------


def _create(client, user, conn, **plug):
    return client.post(
        "/api/posts",
        json={"content": "hello", "social_connection_id": str(conn.id), **plug},
        headers=auth_headers(user),
    )


def test_create_saves_plug_with_default_window(client, db, user):
    conn = make_x_connection(db, user)
    resp = _create(client, user, conn, plug_min_likes=10, plug_reply="  more  ", plug_repost=True)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert (body["plug_min_likes"], body["plug_window_minutes"], body["plug_reply"], body["plug_repost"]) == (
        10, 1440, "more", True,
    )
    assert body["auto_plug_runs"] == []


def test_create_refuses_plug_with_no_action(client, db, user):
    conn = make_x_connection(db, user)
    resp = _create(client, user, conn, plug_min_likes=10, plug_reply="  ", plug_repost=False)
    assert resp.status_code == 422 and resp.json()["code"] == "auto_plug_no_action"


def test_create_refuses_plug_on_linkedin_only(client, db, user):
    conn = make_linkedin_connection(db, user)
    resp = _create(client, user, conn, plug_min_likes=10, plug_repost=True)
    assert resp.status_code == 422 and resp.json()["code"] == "capability_unsupported"


def test_create_refuses_reply_past_account_limit(client, db, user):
    conn = make_bluesky_connection(db, user)
    resp = _create(client, user, conn, plug_min_likes=10, plug_reply="x" * 301)
    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert body["code"] == "auto_plug_reply_too_long" and body["limit"] == 300


def test_create_refuses_unknown_window(client, db, user):
    conn = make_x_connection(db, user)
    resp = _create(client, user, conn, plug_min_likes=10, plug_window_minutes=90, plug_repost=True)
    assert resp.status_code == 422


def test_narrow_endpoint_edits_while_watching_and_refuses_once_settled(client, db, user):
    conn = make_x_connection(db, user)
    post = _plugged(db, user, conn)
    run = _run(db, _published_row(db, user, post, conn))
    resp = client.put(
        f"/api/posts/{post.id}/auto-plug", json={"plug_min_likes": 25, "plug_window_minutes": 360},
        headers=auth_headers(user),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["plug_min_likes"] == 25
    (summary,) = body["auto_plug_runs"]
    assert summary["status"] == "watching" and summary["min_likes"] == 25
    db.refresh(run)
    assert run.deadline_at - run.started_at == timedelta(minutes=360)

    resp = client.put(f"/api/posts/{post.id}/auto-plug", json={"plug_min_likes": None}, headers=auth_headers(user))
    assert resp.status_code == 200
    db.refresh(run)
    assert run.status == CANCELED and run.error_code == codes.PLUG_REMOVED

    resp = client.put(f"/api/posts/{post.id}/auto-plug", json={"plug_min_likes": 5, "plug_repost": True}, headers=auth_headers(user))
    assert resp.status_code == 409 and resp.json()["code"] == "auto_plug_settled"
