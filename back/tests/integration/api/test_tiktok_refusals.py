"""TikTok's explicit refusals: terminal with a reason, never retried as a lost transfer."""
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import httpx
import pytest

from app.config import settings
from app.models.scheduled_post import ScheduledPost
from app.services.connectors.tiktok import API
from app.services.publish.error_summary import public_delivery_error
from app.services.publish.async_delivery import transfer_started
from app.tasks.publisher import publish_scheduled_post
from tests.factories import auth_headers
from tests.integration.api.test_tiktok_delivery import api_response, creator, setup  # noqa: F401
from tests.factories.credits import grant_channels


def refusal(status, code):
    return httpx.Response(status, json={"data": {}, "error": {"code": code, "message": "words no one fixes"}})


def confirmed_row(client, db, setup, mock_http, monkeypatch, *, direct=False):  # noqa: F811
    user, conn, post, file = setup
    route = f"/api/posts/{post.id}/tiktok/{conn.id}"
    headers = auth_headers(user)
    creator(mock_http)
    preview = client.get(route + "/preview", headers=headers).json()
    monkeypatch.setattr(settings, "frontend_url", "https://postory.io")
    opts = {"post_type": "video", "post_mode": "DIRECT_POST" if direct else "MEDIA_UPLOAD"}
    if direct:
        opts.update(privacy_level="SELF_ONLY")
    body = {"version": preview["version"], "caption": "approved", "media_ids": [str(file.id)],
            "options": opts, "music_consent": True, "idempotency_key": str(uuid4())}
    response = client.post(route + "/confirm", headers=headers, json=body)
    assert response.status_code == 200, response.text
    row = db.get(ScheduledPost, UUID(response.json()["delivery_id"]))
    row.status = "publishing"
    db.commit()
    return row


@pytest.mark.parametrize("status,code,failure_code,reason", [
    (403, "spam_risk_too_many_posts", "client_error", "tiktok_posting_limit"),
    (403, "reached_active_user_cap", "client_error", "tiktok_posting_limit"),
    (403, "spam_risk_too_many_pending_share", "client_error", "tiktok_posting_limit"),
    (403, "spam_risk_user_banned_from_posting", "client_error", "tiktok_account_banned"),
    (400, "privacy_level_option_mismatch", "client_error", "tiktok_privacy_changed"),
    (403, "unaudited_client_can_only_post_to_private_accounts", "client_error", "tiktok_private_account_required"),
    (403, "url_ownership_unverified", "client_error", "tiktok_media_download"),
    (403, "app_version_check_failed", "client_error", "tiktok_app_update"),
    (400, "invalid_param", "client_error", None),
    (429, "rate_limit_exceeded", "rate_limited", None),
    (401, "access_token_invalid", "auth", None),
    (401, "scope_not_authorized", "auth", None),
])
def test_init_refusal_is_terminal_with_its_reason(client, db, setup, mock_http, monkeypatch,  # noqa: F811
                                                  status, code, failure_code, reason):
    row = confirmed_row(client, db, setup, mock_http, monkeypatch)
    init = mock_http.post(API + "/post/publish/inbox/video/init/").mock(return_value=refusal(status, code))
    status_check = mock_http.post(API + "/post/publish/status/fetch/").mock(return_value=api_response({"status": "PROCESSING_UPLOAD"}))
    publish_scheduled_post.apply(args=[str(row.id)])
    db.refresh(row)
    assert (row.status, row.failure_code, row.media_reason) == ("failed", failure_code, reason), row.last_error
    assert "tiktok_state" not in (row.confirmed_settings or {})
    assert not transfer_started(row) and row.next_retry_at is None
    assert init.call_count == 1 and not status_check.called
    assert "could already exist" not in (row.last_error or "")


def test_init_server_error_stays_ambiguous(client, db, setup, mock_http, monkeypatch):  # noqa: F811
    row = confirmed_row(client, db, setup, mock_http, monkeypatch)
    init = mock_http.post(API + "/post/publish/inbox/video/init/").mock(
        return_value=httpx.Response(503, json={"error": {"code": "internal_error"}}))
    publish_scheduled_post.apply(args=[str(row.id)])
    db.refresh(row)
    assert row.status == "publishing" and transfer_started(row)
    assert row.confirmed_settings["tiktok_state"]["phase"] == "starting"
    assert init.call_count == 1


def test_creator_refusal_before_init_is_terminal(client, db, setup, mock_http, monkeypatch):  # noqa: F811
    row = confirmed_row(client, db, setup, mock_http, monkeypatch, direct=True)
    mock_http.post(API + "/post/publish/creator_info/query/").mock(return_value=refusal(403, "spam_risk_too_many_posts"))
    init = mock_http.post(API + "/post/publish/video/init/").mock(return_value=api_response({"publish_id": "x"}))
    publish_scheduled_post.apply(args=[str(row.id)])
    db.refresh(row)
    assert (row.status, row.failure_code, row.media_reason) == ("failed", "client_error", "tiktok_posting_limit")
    assert not init.called and not transfer_started(row)


@pytest.mark.parametrize("fail_reason,failure_code,reason", [
    ("file_format_check_failed", "client_error", "tiktok_file_format"),
    ("duration_check_failed", "client_error", "tiktok_duration"),
    ("frame_rate_check_failed", "client_error", "tiktok_frame_rate"),
    ("picture_size_check_failed", "client_error", "tiktok_photo_size"),
    ("video_pull_failed", "client_error", "tiktok_media_download"),
    ("photo_pull_failed", "client_error", "tiktok_media_download"),
    ("publish_cancelled", "client_error", "tiktok_cancelled"),
    ("spam_risk_text", "client_error", "tiktok_spam_text"),
    ("spam_risk", "client_error", "tiktok_spam_text"),
    ("spam_risk_too_many_posts", "client_error", "tiktok_posting_limit"),
    ("spam_risk_user_banned_from_posting", "client_error", "tiktok_account_banned"),
    ("internal", "client_error", None),
    ("auth_removed", "auth", None),
])
def test_failed_transfer_carries_its_reason(client, db, setup, mock_http, monkeypatch,  # noqa: F811
                                            fail_reason, failure_code, reason):
    row = confirmed_row(client, db, setup, mock_http, monkeypatch)
    mock_http.post(API + "/post/publish/inbox/video/init/").mock(return_value=api_response({"publish_id": "transfer"}))
    mock_http.post(API + "/post/publish/status/fetch/").mock(
        return_value=api_response({"status": "FAILED", "fail_reason": fail_reason}))
    publish_scheduled_post.apply(args=[str(row.id)])
    db.refresh(row)
    assert (row.status, row.failure_code, row.media_reason) == ("failed", failure_code, reason), row.last_error
    text = public_delivery_error(row.failure_code, row.last_error, row.status, row.media_reason)
    assert fail_reason not in text
    if reason:
        assert text.startswith("TikTok") or "TikTok" in text


@pytest.mark.parametrize("code", ["spam_risk_too_many_posts", "spam_risk_user_banned_from_posting", "reached_active_user_cap"])
def test_preview_says_the_creator_cannot_post(client, db, setup, mock_http, code):  # noqa: F811
    user, conn, post, file = setup
    route = f"/api/posts/{post.id}/tiktok/{conn.id}"
    headers = auth_headers(user)
    mock_http.post(API + "/post/publish/creator_info/query/").mock(return_value=refusal(403, code))
    response = client.get(route + "/preview", headers=headers)
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "tiktok_creator_cannot_post"
    assert response.json()["provider_code"] == code
    body = {"version": "0" * 64, "caption": "c", "media_ids": [str(file.id)], "music_consent": True,
            "options": {"post_type": "video", "post_mode": "DIRECT_POST", "privacy_level": "SELF_ONLY"},
            "idempotency_key": str(uuid4())}
    confirm = client.post(route + "/confirm", headers=headers, json=body)
    assert (confirm.status_code, confirm.json()["code"]) == (409, "tiktok_creator_cannot_post")
    assert not db.query(ScheduledPost).filter_by(post_id=post.id).count()


def test_preview_other_refusal_stays_a_request_failure(client, db, setup, mock_http):  # noqa: F811
    user, conn, post, _file = setup
    mock_http.post(API + "/post/publish/creator_info/query/").mock(
        return_value=httpx.Response(503, json={"error": {"code": "internal_error"}}))
    response = client.get(f"/api/posts/{post.id}/tiktok/{conn.id}/preview", headers=auth_headers(user))
    assert response.status_code == 502 and response.json()["code"] == "tiktok_request_failed"


# ── TikTok beside other accounts: the others go ahead (defect 6) ─────────────
@pytest.fixture
def mixed(db, setup):  # noqa: F811
    from tests.factories import make_connection

    from decimal import Decimal


    user, tiktok_conn, post, _file = setup
    # Free includes one account: a bought slot keeps the second one active.
    grant_channels(db, user)
    other = make_connection(db, user, platform="bluesky", token_expires_at=datetime.now(timezone.utc) + timedelta(hours=8))
    db.commit()
    return user, tiktok_conn, other, post


def test_schedule_with_tiktok_schedules_the_others(client, db, mixed):
    user, tiktok_conn, other, post = mixed
    when = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
    response = client.post("/api/v1/scheduled-posts/", headers=auth_headers(user), json={
        "post_id": str(post.id), "entries": [
            {"social_connection_id": str(tiktok_conn.id), "scheduled_at": when},
            {"social_connection_id": str(other.id), "scheduled_at": when}]})
    assert response.status_code == 201, response.text
    rows = db.query(ScheduledPost).filter_by(post_id=post.id).all()
    assert [r.social_connection_id for r in rows] == [other.id]
    url = response.json()["tiktok_preview_url"]
    assert "/calendar/tiktok?" in url and f"account={tiktok_conn.id}" in url and "at=" in url
    alone = client.post("/api/v1/scheduled-posts/", headers=auth_headers(user), json={
        "post_id": str(post.id), "entries": [{"social_connection_id": str(tiktok_conn.id), "scheduled_at": when}]})
    assert (alone.status_code, alone.json()["code"]) == (409, "tiktok_consent_required")


def test_plan_with_tiktok_applies_the_others(client, db, mixed):
    user, tiktok_conn, other, post = mixed
    when = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
    response = client.put(f"/api/v1/scheduled-posts/plans/{post.id}", headers=auth_headers(user), json={
        "create": [{"social_connection_id": str(tiktok_conn.id), "scheduled_at": when},
                   {"social_connection_id": str(other.id), "scheduled_at": when}]})
    assert response.status_code == 200, response.text
    assert [r.social_connection_id for r in db.query(ScheduledPost).filter_by(post_id=post.id)] == [other.id]
    assert f"account={tiktok_conn.id}" in response.json()["tiktok_preview_url"]


def test_publish_now_with_tiktok_publishes_the_others(client, db, mixed, monkeypatch):
    from types import SimpleNamespace

    from app.api.routes import publish_tasks as route
    from app.services.publish import batch as publish_batch

    user, tiktok_conn, other, post = mixed
    calls = []
    monkeypatch.setattr(publish_batch.publish_post_task, "delay",
                        lambda **kwargs: calls.append(kwargs) or SimpleNamespace(id=f"celery-{len(calls)}"))
    monkeypatch.setattr(publish_batch, "try_acquire_publish_task", lambda *_args: True)
    monkeypatch.setattr(route, "get_user_publish_tasks", lambda *_args: set(), raising=False)
    response = client.post("/api/publish-tasks/batch", headers=auth_headers(user), json={
        "post_id": str(post.id), "connection_ids": [str(tiktok_conn.id), str(other.id)]})
    assert response.status_code == 200, response.text
    assert [c["connection_id"] for c in calls] == [str(other.id)]
    url = response.json()["tiktok_preview_url"]
    assert f"account={tiktok_conn.id}" in url and "at=" not in url


def _poll_flow(mock_http, *, init=None, poll=None):
    mock_http.post(API + "/post/publish/inbox/video/init/").mock(
        side_effect=init or (lambda request: api_response({"publish_id": "transfer"})))
    mock_http.post(API + "/post/publish/status/fetch/").mock(
        side_effect=poll or (lambda request: api_response({"status": "PROCESSING_UPLOAD"})))


@pytest.mark.parametrize("call", ["init", "poll"])
@pytest.mark.parametrize("rotated", [False, True])
def test_dead_token_fails_as_auth_and_expires_the_connection(client, db, setup, mock_http, monkeypatch,  # noqa: F811
                                                             call, rotated):
    """A 401 access_token_invalid at the init or the status poll fails the row as auth (reconnect)
    AND marks the connection expired, as creator_info does — unless the token was rotated
    meanwhile."""
    _, conn, _, _ = setup
    row = confirmed_row(client, db, setup, mock_http, monkeypatch)
    assert conn.token_status == "valid"

    def dead(request):
        if rotated:
            conn.access_token = "rotated-meanwhile"
            db.commit()
        return refusal(401, "access_token_invalid")

    _poll_flow(mock_http, **{call: dead})
    publish_scheduled_post.apply(args=[str(row.id)])
    db.refresh(row)
    db.refresh(conn)
    assert (row.status, row.failure_code) == ("failed", "auth"), row.last_error
    assert conn.token_status == ("valid" if rotated else "expired")


def test_failed_transfer_auth_removed_expires_the_connection(client, db, setup, mock_http, monkeypatch):  # noqa: F811
    _, conn, _, _ = setup
    row = confirmed_row(client, db, setup, mock_http, monkeypatch)
    _poll_flow(mock_http, poll=lambda request: api_response({"status": "FAILED", "fail_reason": "auth_removed"}))
    publish_scheduled_post.apply(args=[str(row.id)])
    db.refresh(row)
    db.refresh(conn)
    assert (row.status, row.failure_code, conn.token_status) == ("failed", "auth", "expired")


def test_other_poll_refusal_keeps_the_connection_valid(client, db, setup, mock_http, monkeypatch):  # noqa: F811
    _, conn, _, _ = setup
    row = confirmed_row(client, db, setup, mock_http, monkeypatch)
    _poll_flow(mock_http, poll=lambda request: refusal(403, "scope_not_authorized"))
    publish_scheduled_post.apply(args=[str(row.id)])
    db.refresh(row)
    db.refresh(conn)
    assert row.status == "failed" and conn.token_status == "valid"


def test_confirm_refuses_a_video_outside_tiktok_spec(client, db, setup, mock_http, monkeypatch):  # noqa: F811
    """The web confirm schedules through the same media preflight: a 15 fps video gets
    TikTok's frame-rate issue and no delivery row."""
    user, conn, post, file = setup
    file.frame_rate, file.width, file.height = 15.0, 1080, 1920
    db.commit()
    route = f"/api/posts/{post.id}/tiktok/{conn.id}"
    headers = auth_headers(user)
    creator(mock_http)
    preview = client.get(route + "/preview", headers=headers).json()
    body = {"version": preview["version"], "caption": "approved", "media_ids": [str(file.id)],
            "options": {"post_type": "video", "post_mode": "MEDIA_UPLOAD"}, "music_consent": True,
            "idempotency_key": str(uuid4())}
    response = client.post(route + "/confirm", headers=headers, json=body)
    assert response.status_code == 400, response.text
    assert "23-60 frames per second" in response.text
    assert not db.query(ScheduledPost).filter_by(post_id=post.id).count()


def test_several_tiktok_accounts_wait_in_one_link(client, db, mixed):
    """Two TikTok accounts on one post: the link names the first and carries the other, alone or beside other networks."""
    from urllib.parse import parse_qs, urlsplit

    from tests.factories import make_connection

    user, tiktok_conn, other, post = mixed
    second = make_connection(db, user, platform="tiktok", granted_scopes="video.upload video.publish",
                             token_expires_at=datetime.now(timezone.utc) + timedelta(hours=8))
    grant_channels(db, user)
    db.commit()
    when = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()

    def send(*accounts):
        return client.post("/api/v1/scheduled-posts/", headers=auth_headers(user), json={
            "post_id": str(post.id), "entries": [{"social_connection_id": str(a.id), "scheduled_at": when} for a in accounts]})

    alone = send(tiktok_conn, second)
    assert (alone.status_code, alone.json()["code"]) == (409, "tiktok_consent_required")
    beside = send(tiktok_conn, second, other)
    assert beside.status_code == 201, beside.text
    for url in (alone.json()["preview_url"], beside.json()["tiktok_preview_url"]):
        query = parse_qs(urlsplit(url).query)
        assert query["account"] == [str(tiktok_conn.id)] and query["at"] == [when]
        assert query["next"] == [f"{second.id}@{when}"]


def test_next_free_slot_beside_others_keeps_its_time(client, db, mixed):
    """`when: next_slot` for TikTok beside another account: the confirmation starts at that slot, never at "post now"."""
    from tests.test_posting_queue import _save_slots

    user, tiktok_conn, other, post = mixed
    for conn in (tiktok_conn, other):
        _save_slots(db, user, conn)
    db.commit()
    entries = [{"social_connection_id": str(c.id), "when": "next_slot"} for c in (tiktok_conn, other)]
    created = client.post("/api/v1/scheduled-posts/", headers=auth_headers(user),
                          json={"post_id": str(post.id), "entries": entries})
    assert created.status_code == 201, created.text
    assert "at=" in created.json()["tiktok_preview_url"]
    plan = client.put(f"/api/v1/scheduled-posts/plans/{post.id}", headers=auth_headers(user), json={"create": entries[:1]})
    assert plan.status_code == 409 and "at=" in plan.json()["preview_url"]
