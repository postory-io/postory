"""TikTok's explicit refusals: terminal with a reason, never retried as a lost transfer."""
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.config import settings
from app.models.scheduled_post import ScheduledPost
from app.services import publish_failure_codes as codes
from app.services.connectors.tiktok import API, CREATOR_CANNOT_POST, declined
from app.services.publish.error_summary import public_delivery_error
from app.services.publish.async_delivery import transfer_started
from app.tasks.publisher import publish_scheduled_post
from tests.factories import auth_headers
from tests.integration.api.test_tiktok_delivery import api_response, ask, choose, creator, queued, setup  # noqa: F401
from tests.factories.credits import grant_channels


def refusal(status, code):
    return httpx.Response(status, json={"data": {}, "error": {"code": code, "message": "words no one fixes"}})


def confirmed_row(client, db, setup, mock_http, monkeypatch, *, direct=False):  # noqa: F811
    creator(mock_http)
    monkeypatch.setattr(settings, "frontend_url", "https://postory.io")
    return queued(client, db, setup, **({"privacy_level": "SELF_ONLY"} if direct else {"post_mode": "MEDIA_UPLOAD"}))


#: Every code TikTok answers with that we know: what the row fails as, and why.
KNOWN_CODES = [
    ("spam_risk_too_many_posts", "client_error", "tiktok_posting_limit"),
    ("reached_active_user_cap", "client_error", "tiktok_posting_limit"),
    ("spam_risk_too_many_pending_share", "client_error", "tiktok_posting_limit"),
    ("spam_risk_user_banned_from_posting", "client_error", "tiktok_account_banned"),
    ("privacy_level_option_mismatch", "client_error", "tiktok_privacy_changed"),
    ("unaudited_client_can_only_post_to_private_accounts", "client_error", "tiktok_private_account_required"),
    ("url_ownership_unverified", "client_error", "tiktok_media_download"),
    ("video_pull_failed", "client_error", "tiktok_media_download"),
    ("photo_pull_failed", "client_error", "tiktok_media_download"),
    ("app_version_check_failed", "client_error", "tiktok_app_update"),
    ("file_format_check_failed", "client_error", "tiktok_file_format"),
    ("duration_check_failed", "client_error", "tiktok_duration"),
    ("frame_rate_check_failed", "client_error", "tiktok_frame_rate"),
    ("picture_size_check_failed", "client_error", "tiktok_photo_size"),
    ("publish_cancelled", "client_error", "tiktok_cancelled"),
    ("spam_risk_text", "client_error", "tiktok_spam_text"),
    ("spam_risk", "client_error", "tiktok_spam_text"),
    ("invalid_param", "client_error", None),
    ("internal", "client_error", None),
    ("rate_limit_exceeded", "rate_limited", None),
    ("access_token_invalid", "auth", None),
    ("scope_not_authorized", "auth", None),
    ("auth_removed", "auth", None),
]


def test_every_known_code_maps_to_its_failure_and_public_reason():
    for code, failure_code, reason in KNOWN_CODES:
        exc = declined(code)
        assert codes.carried_media_reason(exc) == reason, code
        assert exc.status_code == {"client_error": 422, "rate_limited": 429, "auth": 401}[failure_code], code
        text = public_delivery_error(failure_code, "raw", "failed", reason)
        assert code not in text
        assert not reason or "TikTok" in text, code


@pytest.mark.parametrize("status,code,failure_code,reason", [
    (403, "spam_risk_too_many_posts", "client_error", "tiktok_posting_limit"),
    (400, "invalid_param", "client_error", None),
    (429, "rate_limit_exceeded", "rate_limited", None),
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


def test_failed_transfer_carries_its_reason(client, db, setup, mock_http, monkeypatch):  # noqa: F811
    row = confirmed_row(client, db, setup, mock_http, monkeypatch)
    _poll_flow(mock_http, poll=lambda request: api_response({"status": "FAILED", "fail_reason": "duration_check_failed"}))
    publish_scheduled_post.apply(args=[str(row.id)])
    db.refresh(row)
    assert (row.status, row.failure_code, row.media_reason) == ("failed", "client_error", "tiktok_duration"), row.last_error


def test_the_composer_is_told_the_creator_cannot_post(client, db, setup, mock_http):  # noqa: F811
    assert CREATOR_CANNOT_POST == {"spam_risk_too_many_posts", "spam_risk_user_banned_from_posting", "reached_active_user_cap"}
    code = "reached_active_user_cap"
    user, conn, _post, _file = setup
    lookup = mock_http.post(API + "/post/publish/creator_info/query/")
    lookup.mock(return_value=refusal(403, code))
    response = client.get(f"/api/accounts/tiktok/{conn.id}/creator", headers=auth_headers(user))
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "tiktok_creator_cannot_post"
    assert response.json()["provider_code"] == code
    lookup.mock(return_value=httpx.Response(503, json={"error": {"code": "internal_error"}}))
    response = client.get(f"/api/accounts/tiktok/{conn.id}/creator", headers=auth_headers(user))
    assert response.status_code == 502 and response.json()["code"] == "tiktok_request_failed"


# ── TikTok beside other accounts: one ask, every delivery ─────────────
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


@pytest.mark.parametrize("surface", ["schedule", "plan"])
def test_tiktok_is_scheduled_with_the_other_accounts(client, db, mixed, surface):
    user, tiktok_conn, other, post = mixed
    choose(db, (user, tiktok_conn, post, None), privacy_level="SELF_ONLY")
    when = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
    entries = [{"social_connection_id": str(c.id), "scheduled_at": when} for c in (tiktok_conn, other)]
    if surface == "schedule":
        response = client.post("/api/v1/scheduled-posts/", headers=auth_headers(user),
                               json={"post_id": str(post.id), "entries": entries})
    else:
        response = client.put(f"/api/v1/scheduled-posts/plans/{post.id}", headers=auth_headers(user), json={"create": entries})
    assert response.status_code in (200, 201), response.text
    rows = db.query(ScheduledPost).filter_by(post_id=post.id).all()
    assert {r.social_connection_id for r in rows} == {tiktok_conn.id, other.id}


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


def test_a_video_outside_tiktok_spec_is_not_queued(client, db, setup):  # noqa: F811
    """A 15 fps video gets TikTok's frame-rate issue and no delivery row."""
    _user, _conn, post, file = setup
    file.frame_rate, file.width, file.height = 15.0, 1080, 1920
    choose(db, setup, post_mode="MEDIA_UPLOAD")
    response = ask(client, setup)
    assert response.status_code == 400, response.text
    assert "23-60 frames per second" in response.text
    assert not db.query(ScheduledPost).filter_by(post_id=post.id).count()
