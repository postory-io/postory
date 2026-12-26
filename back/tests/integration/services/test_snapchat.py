"""Snapchat's Public Profile: connect, token refresh, the encrypted upload over
several runs, the one post request, review, delete and the preview gate.

Real routes, connector, provider, delivery rows and locks; only Snap's HTTP (respx)
and R2's bytes are stubbed. ``FakeSnap`` keeps what it was sent and answers in the
shapes of developers.snap.com/marketing-api/Public-Profile-API.
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import respx
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from fastapi import HTTPException

from app.config import settings
from app.models.social_connection import SocialConnection
from app.services import publish_failure_codes as codes
from app.services.connectors import snapchat, snapchat_publish as sp
from app.services.networks import deletion
from app.services.networks.base import PartRequest
from app.services.networks.settings_models import SnapchatSettings
from app.services.networks.snapchat import PROVIDER
from app.services.publish import async_delivery
from tests.factories import (
    auth_headers,
    make_connection,
    make_post,
    make_post_media,
    make_scheduled_post,
    make_user,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

PROFILE = "9f9e0a5c-3c0c-4a39-9d0b-000000000001"
BASE = f"{snapchat.API}/v1/public_profiles/{PROFILE}"
VIDEO = bytes(range(256)) * 10 + b"tail"  # no multiple of 16: the last part is padded
SPOTLIGHT, STORY = SnapchatSettings(), SnapchatSettings(post_type="story", story_duration="TWO_DAYS")
MY_PROFILE = {"request_status": "SUCCESS", "public_profile": {
    "id": PROFILE, "organization_id": "org-1", "display_name": "Reverie", "snap_user_name": "reverie",
    "subscriber_count": "42", "profile_type": "PUBLIC", "profile_tier": "TIER_1",
    "logo_urls": {"manage_profile_logo_url": "https://cf-st.sc-cdn.net/a.jpg"}}}


class FakeSnap:
    def __init__(self):
        self.uploads: list[dict] = []
        self.parts: dict[int, bytes] = {}
        self.finalized = 0
        self.posts: list[tuple[str, dict]] = []
        self.post_answer = None  # a response or an exception instead of success
        self.review = ["LIVE"]
        self.part_hook = None

    def media(self, request):
        body = json.loads(request.content)
        self.uploads.append(body)
        self.parts = {}
        n = len(self.uploads)
        path = f"/us/v1/public_profiles/{PROFILE}/media/m{n}/multipart-upload"
        return httpx.Response(200, json={"request_status": "SUCCESS", "media_id": f"m{n}", "add_path": path + "?a=1",
                                         "finalize_path": path + "?f=1"})

    def multipart(self, request):
        assert request.url.host == "businessapi.snapchat.com"
        raw = request.content
        if b"FINALIZE" in raw:
            self.finalized += 1
            return httpx.Response(200, json={"request_status": "SUCCESS"})
        number = int(re.search(rb'name="part_number"\r\n\r\n(\d+)', raw).group(1))
        head = raw.index(b'name="file"')
        start = raw.index(b"\r\n\r\n", head) + 4
        boundary = raw[:raw.index(b"\r\n")]
        self.parts[number] = raw[start:raw.index(b"\r\n" + boundary, start)]
        if self.part_hook and (answer := self.part_hook()) is not None:
            return answer
        return httpx.Response(200, json={"request_status": "SUCCESS"})

    def file(self) -> bytes:
        """The file as Snap decrypts it from the parts it holds."""
        key, iv = (base64.b64decode(self.uploads[-1][k]) for k in ("key", "iv"))
        decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
        plain = decryptor.update(b"".join(self.parts[n] for n in sorted(self.parts))) + decryptor.finalize()
        unpadder = padding.PKCS7(128).unpadder()
        return unpadder.update(plain) + unpadder.finalize()

    def post(self, request):
        kind = request.url.path.rsplit("/", 1)[-1]
        self.posts.append((kind, json.loads(request.content)))
        if isinstance(self.post_answer, Exception):
            raise self.post_answer
        if self.post_answer is not None:
            return self.post_answer
        body = {"spotlights": {"spotlight_id": "spot-1"}, "stories": {},
                "saved_stories": {"saved_stories": [{"sub_request_status": "SUCCESS", "saved_story": {"id": "sv-1"}}]}}
        return httpx.Response(200, json={"request_status": "SUCCESS", **body[kind]})

    def status(self, _request):
        state = self.review.pop(0) if len(self.review) > 1 else self.review[0]
        return httpx.Response(200, json={"request_status": "SUCCESS", "spotlights": [
            {"sub_request_status": "SUCCESS", "spotlight": {"id": "spot-1", "status": state}}]})


@pytest.fixture(autouse=True)
def _env(monkeypatch, fake_redis):  # noqa: F811
    monkeypatch.setattr(settings, "snapchat_client_id", "client-id")
    monkeypatch.setattr(settings, "snapchat_client_secret", "test-only")
    monkeypatch.setattr("app.services.r2_storage.read_range",
                        lambda key, start, length, bucket=None: VIDEO[start:start + length])
    monkeypatch.setattr(sp, "part_bytes", lambda size: 1024)


@pytest.fixture()
def snap(db):
    server = FakeSnap()
    user = make_user(db, is_admin=True)
    conn = make_connection(db, user, platform="snapchat", platform_user_id=PROFILE, platform_username="reverie",
                           access_token="live", refresh_token="refresh",
                           token_expires_at=datetime.now(timezone.utc) + timedelta(minutes=50))
    post = make_post(db, user, content="Our launch #cars", status="scheduled", social_connection_id=conn.id)
    make_post_media(db, post, media_type="video", mime_type="video/mp4", file_size=len(VIDEO), r2_key="v.mp4",
                    duration_seconds=30, width=1080, height=1920)
    db.commit()
    with respx.mock(assert_all_called=False) as mock:
        mock.post(f"{BASE}/media").mock(side_effect=server.media)
        mock.post(url__regex=r".*/multipart-upload.*").mock(side_effect=server.multipart)
        mock.post(url__regex=r".*/(spotlights|stories|saved_stories)$").mock(side_effect=server.post)
        mock.get(f"{BASE}/spotlights/spot-1").mock(side_effect=server.status)
        yield SimpleNamespace(server=server, user=user, conn=conn, post=post, mock=mock)


def _row(db, snap, **state):
    row = make_scheduled_post(db, snap.user, snap.post, snap.conn, scheduled_at=datetime.now(timezone.utc),
                              status="publishing", confirmed_settings={"snapchat_state": state} if state else None)
    db.commit()
    return row


def _run(db, snap, row, options=SPOTLIGHT):
    req = PartRequest(user_id=snap.user.id, connection_id=snap.conn.id, text="Our launch #cars", post_id=snap.post.id,
                      media_ids=None, reply_to=None, is_first=True, settings={"scheduled_delivery_id": row.id})
    return asyncio.run(sp.publish_snap(db, req, options))


def _state(db, row) -> dict:
    db.expire_all()
    return async_delivery.state(db.get(type(row), row.id), "snapchat")


# ─── the gate, connect, refresh ──────────────────────────────────────────────


def test_only_admins_and_reviewers_see_snapchat_before_snap_approves(client, db):
    normal, reviewer = make_user(db), make_user(db)
    reviewer.is_app_reviewer = True
    db.commit()
    seen = [("snapchat" in [n["platform"] for n in client.get("/api/networks", headers=auth_headers(u)).json()["networks"]],
             client.get("/api/accounts/snapchat/auth-url", headers=auth_headers(u)).status_code)
            for u in (normal, reviewer)]
    assert seen == [(False, 403), (True, 200)]


def test_connecting_stores_the_public_profile_and_its_grant(client, db, snap):
    headers = auth_headers(snap.user)
    token = snap.mock.post(snapchat.TOKEN_URL).respond(200, json={
        "access_token": "new", "refresh_token": "new-refresh", "expires_in": 3600, "scope": snapchat.SCOPE})
    snap.mock.get(f"{snapchat.API}/v1/public_profiles/my_profile").respond(200, json=MY_PROFILE)

    url = client.get("/api/accounts/snapchat/auth-url", headers=headers).json()
    query = parse_qs(urlsplit(url["auth_url"]).query)
    assert query["scope"] == [snapchat.SCOPE] and query["redirect_uri"] == [settings.snapchat_redirect_uri]
    answer = client.post("/api/accounts/snapchat/callback", headers=headers, json={"code": "c", "state": url["state"]})

    assert answer.status_code == 200, answer.text
    assert parse_qs(token.calls[0].request.content.decode())["client_secret"] == ["test-only"]
    db.expire_all()
    conn = db.query(SocialConnection).filter_by(user_id=snap.user.id, platform="snapchat").one()
    assert (conn.platform_user_id, conn.platform_username, conn.platform_display_name) == (PROFILE, "reverie", "Reverie")
    assert conn.followers_count != 42  # privacy §14m: Snap sends the count, we do not store it
    assert (conn.access_token, conn.refresh_token) == ("new", "new-refresh")


def test_an_account_with_no_public_profile_is_told_to_make_one(client, db, snap):
    headers = auth_headers(snap.user)
    snap.mock.post(snapchat.TOKEN_URL).respond(200, json={"access_token": "new", "expires_in": 3600})
    snap.mock.get(f"{snapchat.API}/v1/public_profiles/my_profile").respond(404, json={"request_status": "ERROR"})
    state = client.get("/api/accounts/snapchat/auth-url", headers=headers).json()["state"]
    answer = client.post("/api/accounts/snapchat/callback", headers=headers, json={"code": "c", "state": state})
    assert (answer.status_code, answer.json()["code"]) == (422, "snapchat_no_profile")


@pytest.mark.parametrize("answer, usable, status", [
    (httpx.Response(200, json={"access_token": "next", "refresh_token": "next-r", "expires_in": 3600}), True, "valid"),
    (httpx.Response(400, json={"error": "invalid_grant"}), False, "refresh_failed"),
    (httpx.Response(401, json={"error": "invalid_client"}), None, "valid"),  # our keys, not the user's grant
    (httpx.Response(503), None, "valid"),
])
def test_a_due_token_is_refreshed_and_only_a_dead_grant_asks_for_a_reconnect(db, snap, answer, usable, status):
    from app.services.token_refresh_snapchat import ensure_snapchat_token_fresh

    snap.conn.token_expires_at = datetime.now(timezone.utc) + timedelta(seconds=30)
    db.commit()
    snap.mock.post(snapchat.TOKEN_URL).mock(return_value=answer)
    if usable is None:
        with pytest.raises(HTTPException) as refused:
            asyncio.run(ensure_snapchat_token_fresh(snap.conn, db))
        assert refused.value.status_code == 503
    else:
        assert asyncio.run(ensure_snapchat_token_fresh(snap.conn, db)) is usable
    db.expire_all()
    assert snap.conn.token_status == status
    assert snap.conn.access_token == ("next" if usable else "live")


# ─── the upload ──────────────────────────────────────────────────────────────


def test_a_spotlight_goes_up_encrypted_in_parts_and_is_posted_once(db, snap):
    row = _row(db, snap)
    options = SnapchatSettings(post_type="spotlight", link="https://postory.io/x", locale="uk_UA")

    assert _run(db, snap, row, options) == {"post_id": "spot-1", "permalink": "https://www.snapchat.com/spotlight/spot-1"}
    assert snap.server.file() == VIDEO and sorted(snap.server.parts) == [1, 2, 3] and snap.server.finalized == 1
    assert snap.server.posts == [("spotlights", {"media_id": "m1", "locale": "uk_UA", "link": "https://postory.io/x",
                                                 "description": "Our launch #cars"})]
    state = _state(db, row)
    assert state["phase"] == "complete" and state["key"] is None and state["iv"] is None


def test_an_upload_out_of_time_goes_on_in_the_next_run(db, snap, monkeypatch):
    row = _row(db, snap)
    snap.server.part_hook = lambda: monkeypatch.setattr(sp, "RUN_SECONDS", -1)
    assert async_delivery.is_pending(_run(db, snap, row)) and _state(db, row)["part"] == 2

    monkeypatch.setattr(sp, "RUN_SECONDS", 60)
    snap.server.part_hook = None
    assert _run(db, snap, row)["post_id"] == "spot-1"
    assert len(snap.server.uploads) == 1 and snap.server.file() == VIDEO


def test_a_part_whose_answer_was_lost_goes_again_as_the_same_bytes(db, snap):
    row = _row(db, snap)
    snap.server.part_hook = lambda: httpx.Response(503)
    assert async_delivery.is_pending(_run(db, snap, row))
    first = snap.server.parts[1]
    snap.server.part_hook = None
    assert _run(db, snap, row)["post_id"] == "spot-1"
    assert snap.server.parts[1] == first and snap.server.file() == VIDEO


def test_an_outage_can_be_cancelled_and_does_not_hold_the_post_for_good(db, snap):
    row = _row(db, snap)
    snap.mock.post(f"{BASE}/media").respond(503)
    assert async_delivery.is_pending(_run(db, snap, row))
    db.expire_all()
    row.cancel_requested_at = datetime.now(timezone.utc)
    assert async_delivery.cancel_abandons(row)

    row.cancel_requested_at = None
    state = _state(db, row)
    row.confirmed_settings = {"snapchat_state": {**state, "first_at": state["first_at"] - sp.GIVE_UP_SECONDS - 1}}
    db.commit()
    with pytest.raises(HTTPException) as refused:
        _run(db, snap, row)
    assert (refused.value.status_code, refused.value.failure_code) == (409, codes.RETRIES_EXHAUSTED) and not snap.server.posts


def test_no_post_is_sent_late_in_a_run(db, snap, monkeypatch):
    """Cut off by the task's time limit, it would end unconfirmed though Snap took it."""
    row = _row(db, snap)
    snap.server.part_hook = lambda: monkeypatch.setattr(sp, "RUN_SECONDS", -1) if len(snap.server.parts) == 3 else None
    assert async_delivery.is_pending(_run(db, snap, row)) and not snap.server.finalized
    monkeypatch.setattr(sp, "RUN_SECONDS", 60)
    assert _run(db, snap, row)["post_id"] == "spot-1" and len(snap.server.uploads) == 1
    assert _state(db, row)["key"] is None


def test_a_token_refreshed_meanwhile_is_no_dead_grant(db, snap):
    row = _row(db, snap)

    def refreshed():
        snap.conn.access_token = "newer"
        db.commit()
        return httpx.Response(401)

    snap.server.part_hook = refreshed
    assert async_delivery.is_pending(_run(db, snap, row)) and snap.conn.token_status == "valid"


def test_an_old_upload_is_made_again(db, snap):
    row = _row(db, snap, phase="uploaded", media_id="old", finalize_sent=True,
               media_at=time.time() - sp.MEDIA_LIFE_SECONDS - 1)
    assert _run(db, snap, row)["post_id"] == "spot-1"
    assert snap.server.posts[0][1]["media_id"] == "m1"


def test_a_cancel_during_the_upload_posts_nothing(db, snap):
    row = _row(db, snap)

    def cancel():
        row.cancel_requested_at = datetime.now(timezone.utc)
        db.commit()

    snap.server.part_hook = cancel
    assert async_delivery.is_pending(_run(db, snap, row))
    db.expire_all()
    assert async_delivery.cancel_abandons(row) and len(snap.server.parts) == 1 and not snap.server.posts


# ─── the post ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("options, sent, post_id", [
    (STORY, ("stories", {"media_id": "m1", "customized_ttl": {"ttl": "TWO_DAYS"}}), "story:m1"),
    (SnapchatSettings(post_type="saved_story", title="Launch"),
     ("saved_stories", {"saved_stories": [{"title": "Launch", "snap_sources": [{"media_id": "m1"}]}]}), "saved:sv-1"),
])
def test_a_story_and_a_saved_story(db, snap, options, sent, post_id):
    result = _run(db, snap, _row(db, snap), options)
    assert snap.server.posts == [sent]
    assert result == {"post_id": post_id, "permalink": "https://www.snapchat.com/@reverie"}


@pytest.mark.parametrize("answer", [httpx.ReadTimeout("lost"), httpx.Response(502), httpx.Response(200, json={})])
def test_a_post_with_no_clear_answer_is_never_sent_twice(db, snap, answer):
    row = _row(db, snap)
    snap.server.post_answer = answer
    with pytest.raises(HTTPException) as refused:
        _run(db, snap, row)
    assert refused.value.failure_code == codes.OUTCOME_UNCONFIRMED

    snap.server.post_answer = None
    assert async_delivery.is_pending(_run(db, snap, row))  # another run may still be waiting for it
    row.confirmed_settings = {"snapchat_state": {**_state(db, row), "sent_at": time.time() - sp.ANSWER_SECONDS - 1}}
    db.commit()
    with pytest.raises(HTTPException) as refused:
        _run(db, snap, row)
    assert refused.value.failure_code == codes.OUTCOME_UNCONFIRMED and len(snap.server.posts) == 1


@pytest.mark.parametrize("answer", [httpx.ConnectError("down"), httpx.Response(429, json={"request_status": "ERROR"})])
def test_a_post_that_did_not_go_out_is_sent_again_with_the_same_upload(db, snap, answer):
    row = _row(db, snap)
    snap.server.post_answer = answer
    assert async_delivery.is_pending(_run(db, snap, row))
    assert not PROVIDER.transfer_committed(_state(db, row))
    snap.server.post_answer = None
    assert _run(db, snap, row)["post_id"] == "spot-1" and len(snap.server.uploads) == 1


@pytest.mark.parametrize("error, reason", [
    ("VALIDATION_ERROR_INVALID_SPOTLIGHT_LINK", codes.SNAPCHAT_LINK),
    ("VALIDATION_ERROR_OVERLAY_REQUIRES_VERTICAL_VIDEO", codes.SNAPCHAT_LINK_VERTICAL),
    ("MEDIA_INVALID", codes.SNAPCHAT_MEDIA),
])
def test_a_refusal_names_its_reason_and_nothing_counts_as_sent(db, snap, error, reason):
    row = _row(db, snap)
    snap.server.post_answer = httpx.Response(400, json={"request_status": "ERROR", "error_code": error})
    with pytest.raises(HTTPException) as refused:
        _run(db, snap, row)
    assert refused.value.media_reason == reason and not _state(db, row)["sent_at"]


def test_an_expired_upload_starts_afresh(db, snap):
    row = _row(db, snap)
    snap.server.post_answer = httpx.Response(400, json={"request_status": "ERROR", "error_code": "MEDIA_EXPIRED"})
    assert async_delivery.is_pending(_run(db, snap, row)) and set(_state(db, row)) == {"phase", "first_at"}
    snap.server.post_answer = None
    assert _run(db, snap, row)["post_id"] == "spot-1" and len(snap.server.uploads) == 2


def test_a_dead_grant_marks_the_account_for_reconnect(db, snap):
    snap.server.post_answer = httpx.Response(401, json={"request_status": "ERROR"})
    with pytest.raises(HTTPException) as refused:
        _run(db, snap, _row(db, snap))
    db.expire_all()
    assert refused.value.status_code == 401 and snap.conn.token_status == "expired"


# ─── review, delete ──────────────────────────────────────────────────────────


def test_a_spotlight_waits_for_snaps_review(db, snap):
    row = _row(db, snap)
    snap.server.review = ["SUBMITTED", "LIVE"]
    assert async_delivery.is_pending(_run(db, snap, row))
    assert _run(db, snap, row)["post_id"] == "spot-1" and len(snap.server.posts) == 1


def test_a_rejected_spotlight_fails_with_its_reason_and_a_retry_posts_anew(db, snap):
    row = _row(db, snap)
    snap.server.review = ["REJECTED"]
    with pytest.raises(HTTPException) as refused:
        _run(db, snap, row)
    assert refused.value.media_reason == codes.SNAPCHAT_REJECTED and _state(db, row) == {}


def test_a_spotlight_in_review_outlives_its_deleted_file(db, snap):
    from app.models.post_media import PostMedia

    row = _row(db, snap)
    snap.server.review = ["SUBMITTED", "LIVE"]
    assert async_delivery.is_pending(_run(db, snap, row))
    db.query(PostMedia).filter_by(post_id=snap.post.id).delete()
    db.commit()
    assert _run(db, snap, row)["post_id"] == "spot-1"


def test_a_review_that_takes_long_counts_as_sent(db, snap):
    row = _row(db, snap, phase="reviewing", post_id="spot-1", sent_at=time.time() - sp.REVIEW_SECONDS - 1,
               permalink="https://www.snapchat.com/spotlight/spot-1")
    snap.server.review = ["SUBMITTED"]
    assert _run(db, snap, row)["post_id"] == "spot-1"


@pytest.mark.parametrize("post_id, path, status, outcome", [
    ("spot-1", "spotlights/spot-1", 200, deletion.DELETED),
    ("saved:sv-1", "saved_stories/sv-1", 404, deletion.ALREADY_GONE),
    ("spot-1", "spotlights/spot-1", 429, deletion.RATE_LIMITED),
    ("spot-1", "spotlights/spot-1", 401, deletion.AUTH),
    ("story:m1", None, None, deletion.FORBIDDEN),  # Snap has no call for it: nothing is sent
])
def test_delete_answers_by_status(db, snap, post_id, path, status, outcome):
    if path:
        snap.mock.delete(f"{BASE}/{path}").respond(status, json={"request_status": "SUCCESS" if status == 200 else "ERROR"})
    if outcome in (deletion.DELETED, deletion.ALREADY_GONE):
        assert asyncio.run(sp.delete_snap(db, snap.conn, post_id)) == outcome
    else:
        with pytest.raises(deletion.DeleteFailed) as failed:
            asyncio.run(sp.delete_snap(db, snap.conn, post_id))
        assert failed.value.code == outcome


def test_settings_keep_only_what_the_post_type_takes():
    with pytest.raises(ValueError):
        SnapchatSettings(post_type="spotlight", link="not a url")
    with pytest.raises(ValueError):
        SnapchatSettings(post_type="saved_story", title="x" * 46)


def test_a_refusal_is_logged_by_its_code_and_never_in_snaps_words(caplog):
    """A warning reaches our analytics, and Snap's message can name the profile (privacy §14m)."""
    answer = httpx.Response(403, json={"request_status": "ERROR", "request_id": "req-1", "error_code": "E3003",
                                       "debug_message": "profile qa_snap may not"})
    with caplog.at_level("WARNING"):
        assert snapchat.refused(answer, what="the post").status_code == 422
    assert "E3003" in caplog.text and "req-1" in caplog.text and "qa_snap" not in caplog.text


def test_a_story_is_not_offered_for_deletion_and_a_saved_story_is(db, snap):
    """Snap has no call that deletes a Story, so the delete window says so before the user tries."""
    from app.services.publish.platform_delete import Delivery

    def capability(post_id):
        return Delivery("scheduled", None, snap.conn, "snapchat", [post_id]).capability

    assert [capability(p) for p in ("story:m1", "saved:sv-1", "spot-1")] == ["unsupported", "available", "available"]
