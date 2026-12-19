"""Publication preparation must release DB connections before provider I/O.

Drive the real task and legacy HTTP entry points through real connectors and
SQLAlchemy sessions. Only provider HTTP and X's binary uploader are replaced.
"""

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from tests.factories import (
    auth_headers,
    make_bluesky_connection,
    make_credit_purchase,
    make_post,
    make_post_media,
    make_publish_task,
    make_scheduled_post,
    make_threads_connection,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("entry", ["direct", "scheduled", "legacy"])
@pytest.mark.parametrize("platform", ["x", "threads", "bluesky"])
@pytest.mark.parametrize("media_kind", [None, "image", "video"], ids=["text", "images", "video"])
@pytest.mark.usefixtures("fake_redis")
def test_real_publish_releases_prepare_transaction(
    db, client, mock_http, monkeypatch, entry, platform, media_kind,
):
    import app.tasks.publisher as publisher

    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    make_connection = {"x": make_x_connection, "threads": make_threads_connection,
                       "bluesky": make_bluesky_connection}[platform]
    connection = make_connection(db, user, platform_user_id="account", platform_username="tester")
    post = make_post(db, user, content="Prepared text", social_connection_id=connection.id)
    if platform == "bluesky" and entry != "legacy":
        post.reply_to_platform_post_id = "at://did:plc:peer/app.bsky.feed.post/parent"
    if media_kind:
        make_post_media(db, post, r2_key="prepared-media", media_type=media_kind)
        if platform == "bluesky" and media_kind == "image":
            # A nonce write after blob 1 must not leave a transaction open
            # during image 2's download.
            make_post_media(db, post, r2_key="second-media", position=1)

    row = None
    if entry == "direct":
        row = make_publish_task(db, user, post=post, connection=connection)
    elif entry == "scheduled":
        row = make_scheduled_post(
            db, user, post=post, connection=connection, status="publishing",
        )
    db.commit()
    user_id, connection_id, post_id = user.id, connection.id, post.id
    row_id = row.id if row else None
    active = {"session": db}
    original_factory = publisher.direct.SessionLocal

    def task_session():
        active["session"] = original_factory()
        return active["session"]

    monkeypatch.setattr(publisher.direct, "SessionLocal", task_session)
    monkeypatch.setattr(publisher.scheduled, "SessionLocal", task_session)
    monkeypatch.setattr(publisher.outcomes, "capture_post_published", lambda **kwargs: None)
    monkeypatch.setattr(
        "app.services.r2_storage.generate_presigned_get_url",
        lambda *args, **kwargs: "https://signed.example/prepared-image",
    )
    boundaries = []

    def observe(label):
        boundaries.append(label)
        assert not active["session"].in_transaction(), label

    async def upload_image(*args, **kwargs):
        observe("x-upload")
        return "media-id"

    monkeypatch.setattr("app.services.x_connector_publish._upload_image_to_x", upload_image)
    monkeypatch.setattr("app.services.x_connector_publish._upload_video_to_x", upload_image)

    def pds(method, url, session_user, **kwargs):
        observe("pds " + url.rsplit("/", 1)[-1])
        if url.endswith("uploadBlob"):
            payload = {"blob": {"$type": "blob", "ref": {"$link": "blob-id"},
                                "mimeType": "image/jpeg", "size": 14}}
        elif url.endswith("getServiceAuth"):
            payload = {"token": "video-service-token"}
        else:
            payload = {"uri": "at://did:plc:account/app.bsky.feed.post/published-id", "cid": "post-cid"}
        return httpx.Response(200, json=payload), "fresh-pds-nonce"

    monkeypatch.setattr("app.services.bluesky.oauth.pds_authed_req", pds)
    # Even a web task's last authority callback is made to perform a real DB
    # read here. This pins the close AFTER before_send, not just before upload.
    from app.services.publish import mcp_authorization

    original_authority = mcp_authorization.require_mcp_delivery

    def authority(session, delivery):
        original_authority(session, delivery)
        session.query(PublishTask.id).filter(PublishTask.user_id == user_id).first()

    monkeypatch.setattr(mcp_authorization, "require_mcp_delivery", authority)

    def provider(request):
        observe(f"{request.method} {request.url.path}")
        if request.url.host == "signed.example":
            return httpx.Response(200, content=b"prepared-image")
        if request.url.path.endswith("app.bsky.video.uploadVideo"):
            return httpx.Response(200, json={"jobId": "job-1", "state": "JOB_STATE_PROCESSING"})
        if request.url.path.endswith("app.bsky.video.getJobStatus"):
            return httpx.Response(200, json={"jobStatus": {"blob": {"ref": {"$link": "video-blob"}}}})
        if request.url.host == "api.x.com" and request.url.path == "/2/tweets":
            return httpx.Response(201, json={"data": {"id": "published-id"}})
        if request.url.path.endswith("/threads_publish"):
            return httpx.Response(200, json={"id": "published-id"})
        if request.method == "POST" and request.url.path.endswith("/threads"):
            return httpx.Response(200, json={"id": "container"})
        if request.url.path.endswith("/container"):
            return httpx.Response(200, json={"status": "FINISHED"})
        if request.url.path.endswith("/published-id"):
            return httpx.Response(200, json={"permalink": "https://threads.net/p/published-id"})
        raise AssertionError(f"Unexpected provider call: {request.method} {request.url.path}")

    mock_http.route().mock(side_effect=provider)

    async def no_sleep(*args, **kwargs):
        pass

    monkeypatch.setattr("app.services.connectors.threads_publish.asyncio.sleep", no_sleep)
    if entry == "legacy":
        response = client.post(
            f"/api/accounts/{platform}/publish", headers=auth_headers(user),
            json={"connection_id": str(connection_id), "post_id": str(post_id), "text": post.content},
        )
        assert response.status_code == 200, response.text
    elif entry == "direct":
        result = publisher.publish_post_task.apply(
            args=[str(user_id), str(post_id), platform, str(connection_id), "Prepared text"],
            kwargs={"publish_task_id": str(row_id)},
        )
        assert not result.failed(), result.result
        assert result.result["status"] == "completed"
    else:
        result = publisher.publish_scheduled_post.apply(args=[str(row_id)])
        assert not result.failed(), result.result
        assert result.result["status"] == "published"
    assert boundaries
    db.expire_all()
    if entry == "legacy":
        assert db.query(PublishTask).filter(PublishTask.post_id == post_id).one().status == "success"
    else:
        model = PublishTask if entry == "direct" else ScheduledPost
        assert db.get(model, row_id).status == ("success" if entry == "direct" else "published")


def test_threads_due_refresh_and_publish_have_separate_transactions(
    db, client, mock_http, monkeypatch,
):
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    connection = make_threads_connection(
        db, user, platform_user_id="account",
        token_expires_at=datetime.now(timezone.utc) + timedelta(days=5),
    )
    db.commit()
    boundaries = []

    def provider(request):
        boundaries.append(request.url.path)
        assert not db.in_transaction(), request.url.path
        if request.url.path == "/refresh_access_token":
            return httpx.Response(200, json={"access_token": "fresh-token", "expires_in": 5184000})
        if request.url.path.endswith("/threads_publish"):
            return httpx.Response(200, json={"id": "published"})
        if request.method == "POST":
            return httpx.Response(200, json={"id": "container"})
        return httpx.Response(200, json={"permalink": "https://threads.net/p/published"})

    mock_http.route().mock(side_effect=provider)
    response = client.post(
        "/api/accounts/threads/publish", headers=auth_headers(user),
        json={"connection_id": str(connection.id), "text": "Prepared text"},
    )
    assert response.status_code == 200, response.text
    assert boundaries[0] == "/refresh_access_token"
    db.refresh(connection)
    assert connection.access_token == "fresh-token"
    assert connection.token_status == "valid"


@pytest.mark.parametrize("refused_call", ["uploadBlob", "createRecord"])
@pytest.mark.parametrize("retry_status", [200, 401], ids=["refreshed", "revoked"])
def test_bluesky_pds_retry_uses_committed_snapshots(
    db, client, mock_http, monkeypatch, refused_call, retry_status,
):
    """Release publication reads on both attempts; retain token rotation's lock."""
    import json

    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    connection = make_bluesky_connection(db, user)
    post = make_post(db, user, content="Prepared text", social_connection_id=connection.id)
    if refused_call == "uploadBlob":
        make_post_media(db, post)
    db.commit()
    seen = []
    rotations = []

    def pds(method, url, session_user, **kwargs):
        assert not db.in_transaction(), url
        if url.endswith(refused_call):
            seen.append(session_user["access_token"])
            if len(seen) == 1 or retry_status == 401:
                return httpx.Response(401), "refused-nonce"
        payload = (
            {"blob": {"ref": {"$link": "blob"}}} if url.endswith("uploadBlob") else
            {"uri": "at://did:plc:account/app.bsky.feed.post/published", "cid": "post-cid"}
        )
        return httpx.Response(200, json=payload), "accepted-nonce"

    def rotate(*args):
        # Single-use refresh is intentionally serialized under a row lock;
        # the ordinary PDS requests above must still run transaction-free.
        assert db.in_transaction()
        rotations.append(True)
        return {"access_token": "rotated-access", "refresh_token": "rotated-refresh", "expires_in": 3600}, "auth-nonce"

    monkeypatch.setattr("app.services.bluesky.oauth.pds_authed_req", pds)
    monkeypatch.setattr("app.services.bluesky.oauth.refresh_token_request", rotate)
    monkeypatch.setattr("app.services.bluesky.core._client_id_and_redirect", lambda: ("client", "redirect"))
    monkeypatch.setattr("app.services.bluesky.core._client_secret_jwk", lambda: None)
    monkeypatch.setattr("app.services.r2_storage.generate_presigned_get_url", lambda *args: "https://signed.example/image")

    def download(request):
        assert not db.in_transaction()
        return httpx.Response(200, content=b"image")

    mock_http.get("https://signed.example/image").mock(side_effect=download)
    response = client.post(
        "/api/accounts/bluesky/publish", headers=auth_headers(user),
        json={"connection_id": str(connection.id), "post_id": str(post.id), "text": post.content},
    )
    assert response.status_code == (200 if retry_status == 200 else 403), response.text
    assert rotations == [True]
    assert len(seen) == 2 and seen[1] == "rotated-access"
    db.refresh(connection)
    assert connection.token_status == ("valid" if retry_status == 200 else "expired")
    assert json.loads(connection.platform_auth_meta)["dpop_pds_nonce"] == (
        "accepted-nonce" if retry_status == 200 else "refused-nonce"
    )
    assert db.query(PublishTask).filter(PublishTask.post_id == post.id).count() == (retry_status == 200)
