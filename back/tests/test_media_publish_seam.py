"""Integration tests for the media→connector publish seam.

This is the boundary where a media bug becomes a real, un-undoable audience event:
the connector re-queries `post_media` (user-scoped, uploaded-only), reads each blob
through a *presigned GET* (Meta blocks r2.dev public URLs), and — critically — must
ABORT when an attachment can't be delivered instead of publishing with FEWER
attachments than the user attached. Every contract here is pinned so a future change
to any of them is a deliberate test edit, not a silent behaviour flip.

The exit-criterion cases are I84 (X) and I87 (Threads): the connector is proven
UNREACHED when the request is rejected — no HTTP route is registered, so the autouse
respx guard (`assert_all_mocked=True`) would fail loudly if any network call escaped.

Bluesky needs no DPoP/PDS session mock after all: every image abort fires
BEFORE the first PDS call, so registering no PDS route is what proves createRecord
never ran and the post never went out text-only.
"""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi import HTTPException

from tests.factories import (
    make_bluesky_connection,
    make_post,
    make_post_media,
    make_threads_connection,
    make_x_connection,
)
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration

X_UPLOAD = "https://api.x.com/2/media/upload"
X_TWEETS = "https://api.x.com/2/tweets"
THREADS_BASE = "https://graph.threads.net/v1.0"
DL_PREFIX = "https://r2.test/dl/"


def _mock_x(mock_http, monkeypatch, *, download_status=200):
    """Wire the whole X publish path through respx and record what crossed it.

    Returns a dict with `downloads` (r2 keys fetched, in order) and `tweets` (parsed
    tweet request bodies). The presigned GET is patched to a deterministic host so
    the download order — the thing that proves "uploads follow the caller's order" —
    is observable.
    """
    monkeypatch.setattr(
        "app.services.r2_storage.generate_presigned_get_url",
        lambda key, *a, **k: f"{DL_PREFIX}{key}",
    )
    recorded: dict = {"downloads": [], "tweets": []}

    def _download(request):
        key = str(request.url)[len(DL_PREFIX):]
        recorded["downloads"].append(key)
        if download_status != 200:
            return httpx.Response(download_status)
        return httpx.Response(200, content=b"IMGBYTES")

    counter = {"n": 0}

    def _init(request):
        counter["n"] += 1
        return httpx.Response(200, json={"data": {"id": f"MID{counter['n']}"}})

    def _tweet(request):
        recorded["tweets"].append(json.loads(request.content))
        return httpx.Response(201, json={"data": {"id": "tw1"}})

    mock_http.get(url__startswith=DL_PREFIX).mock(side_effect=_download)
    mock_http.post(f"{X_UPLOAD}/initialize").mock(side_effect=_init)
    mock_http.post(url__regex=rf"{X_UPLOAD}/[^/]+/append").mock(return_value=httpx.Response(200))
    mock_http.post(url__regex=rf"{X_UPLOAD}/[^/]+/finalize").mock(
        return_value=httpx.Response(200, json={"data": {"id": "MID"}})
    )
    mock_http.post(X_TWEETS).mock(side_effect=_tweet)
    return recorded


# --------------------------------------------------------------------------- #
# X
# --------------------------------------------------------------------------- #
async def test_x_uploads_in_caller_order_not_db_order(client, db, user, mock_http, monkeypatch):
    """Explicit media_ids are uploaded in the CALLER's order (the by-id re-index),
    not the rows' DB position order — so each thread part attaches its own image."""
    from app.services.x_connector import publish_to_x

    conn = make_x_connection(db, user)
    post = make_post(db, user, status="scheduled")
    m0 = make_post_media(db, post, status="uploaded", position=0)
    m1 = make_post_media(db, post, status="uploaded", position=1)
    m2 = make_post_media(db, post, status="uploaded", position=2)
    rec = _mock_x(mock_http, monkeypatch)

    await publish_to_x(db, user.id, "hi", conn.id, media_ids=[m2.id, m0.id, m1.id])

    assert rec["downloads"] == [m2.r2_key, m0.r2_key, m1.r2_key]
    assert len(rec["tweets"][0]["media"]["media_ids"]) == 3


async def test_x_drops_cross_tenant_media_id_without_fetching_it(client, db, user, second_user, mock_http, monkeypatch):
    """A media_id owned by a peer is filtered out (user-scoped query) and its
    bytes are never even fetched from R2 — no cross-tenant blob leaks into a publish.
    Since an attachment that does not resolve fails the delivery (400)
    instead of posting the text alone, so nothing is fetched or tweeted at all."""
    from fastapi import HTTPException

    from app.services.x_connector import publish_to_x

    conn = make_x_connection(db, user)
    mine = make_post_media(db, make_post(db, user, status="scheduled"), status="uploaded")
    peer = make_post_media(db, make_post(db, second_user, status="scheduled"), status="uploaded")
    rec = _mock_x(mock_http, monkeypatch)

    with pytest.raises(HTTPException) as refused:
        await publish_to_x(db, user.id, "hi", conn.id, media_ids=[mine.id, peer.id])

    assert refused.value.status_code == 400
    assert rec["downloads"] == []
    assert rec["tweets"] == []


async def test_x_cross_tenant_post_id_404s_before_any_r2_or_http(client, db, user, second_user, monkeypatch):
    """A post_id owned by a peer → 404 raised BEFORE any R2 read or X call. No
    respx route is registered, so any escaped network call would fail the run."""
    from app.services.x_connector import publish_to_x

    conn = make_x_connection(db, user)
    peer_post = make_post(db, second_user, status="scheduled")
    fetched = []
    monkeypatch.setattr(
        "app.services.r2_storage.generate_presigned_get_url",
        lambda key, *a, **k: fetched.append(key) or "x",
    )

    with pytest.raises(HTTPException) as ei:
        await publish_to_x(db, user.id, "hi", conn.id, post_id=peer_post.id)

    assert ei.value.status_code == 404
    assert fetched == []


async def test_x_download_failure_aborts_rather_than_posting_text_only(client, db, user, mock_http, monkeypatch):
    """When the only image's R2 download is not 200, X publish ABORTS loudly
    instead of silently posting the tweet text-only and dropping the attachment — the
    connector boundary must never truncate attachments. No tweet is created."""
    from app.services.x_connector import publish_to_x

    conn = make_x_connection(db, user)
    post = make_post(db, user, status="scheduled")
    media = make_post_media(db, post, status="uploaded")
    rec = _mock_x(mock_http, monkeypatch, download_status=404)

    with pytest.raises(RuntimeError, match="could not be downloaded"):
        await publish_to_x(db, user.id, "hi", conn.id, media_ids=[media.id])

    assert rec["tweets"] == []  # aborted before the create call — nothing posted


async def test_x_publish_403_is_a_4xx_so_the_publisher_never_retries_it(
    client, db, user, mock_http, monkeypatch
):
    """An X 403 must map to a 4xx, not a 502.

    `publish_scheduled_post`/`publish_post_task` classify by OUR status code:
    4xx fails terminally, everything else is a transient Celery retry. X 403s on
    suspended/restricted accounts, missing scopes, duplicate content and the daily
    cap — none of which a 60s retry fixes. A 502 here (the 2026-08-12 prod
    behaviour) burned 3 attempts over ~6 minutes, re-uploading media each time,
    before showing the user the same message. The token is NOT touched: only a
    401 means the credential itself is dead.
    """
    from app.services.x_connector import publish_to_x

    conn = make_x_connection(db, user)
    before = conn.token_status
    mock_http.post(X_TWEETS).mock(
        return_value=httpx.Response(
            403,
            json={"detail": "You are not permitted to perform this action.",
                  "status": 403, "title": "Forbidden"},
        )
    )

    with pytest.raises(HTTPException) as ei:
        await publish_to_x(db, user.id, "hi", conn.id)

    assert 400 <= ei.value.status_code < 500, (
        f"a 403 from X must be a client error, got {ei.value.status_code} — "
        "a 5xx puts it back on the transient-retry path"
    )
    # Not 401/403 on our side either: that is the "reconnect your account"
    # branch, and reconnecting does not un-suspend an account.
    assert ei.value.status_code not in (401, 403)
    # X's 403 body has no code for "this account may not post", so its own
    # words pass through and nothing codes the cause from them.
    assert getattr(ei.value, "failure_code", None) is None
    assert ei.value.detail == "X rejected the post: You are not permitted to perform this action."
    db.refresh(conn)
    assert conn.token_status == before


async def test_x_publish_403_passes_through_other_reasons_verbatim(
    client, db, user, mock_http, monkeypatch
):
    """X 403s on several unrelated things (duplicate content, the daily cap);
    each message passes through as X wrote it."""
    from app.services.x_connector import publish_to_x

    conn = make_x_connection(db, user)
    mock_http.post(X_TWEETS).mock(
        return_value=httpx.Response(
            403,
            json={"detail": "You are not allowed to create a Tweet with duplicate content.",
                  "status": 403, "title": "Forbidden"},
        )
    )

    with pytest.raises(HTTPException) as ei:
        await publish_to_x(db, user.id, "hi", conn.id)

    assert "duplicate content" in ei.value.detail


# --------------------------------------------------------------------------- #
# Threads
# --------------------------------------------------------------------------- #
async def test_threads_uses_presigned_get_never_public_url(client, db, user, mock_http, monkeypatch):
    """The Threads container payload carries the presigned GET URL, never the
    row's `public_url` — Meta blocks r2.dev, so a regression here silently fails
    every Threads image publish."""
    from app.services import connectors

    async def _fresh(conn, db, **kwargs):
        return True

    async def _nosleep(*a, **k):
        return None

    monkeypatch.setattr("app.services.token_refresh.ensure_threads_token_fresh", _fresh)
    monkeypatch.setattr("asyncio.sleep", _nosleep)
    monkeypatch.setattr(
        "app.services.r2_storage.generate_presigned_get_url",
        lambda key, *a, **k: f"{DL_PREFIX}{key}",
    )
    conn = make_threads_connection(db, user)
    post = make_post(db, user, status="scheduled")
    media = make_post_media(db, post, status="uploaded", media_type="image")

    created: dict = {}

    def _create(request):
        created.update(dict(httpx.QueryParams(request.content.decode())))
        return httpx.Response(200, json={"id": "c1"})

    tuid = conn.platform_user_id
    mock_http.post(f"{THREADS_BASE}/{tuid}/threads").mock(side_effect=_create)
    mock_http.get(url__startswith=f"{THREADS_BASE}/c1").mock(
        return_value=httpx.Response(200, json={"status": "FINISHED"})
    )
    mock_http.post(f"{THREADS_BASE}/{tuid}/threads_publish").mock(
        return_value=httpx.Response(200, json={"id": "t1"})
    )
    mock_http.get(url__startswith=f"{THREADS_BASE}/t1").mock(
        return_value=httpx.Response(200, json={"permalink": "https://threads/t1"})
    )

    result = await connectors.publish_to_threads(db, user.id, "hi", conn.id, media_ids=[media.id])

    assert result["thread_id"] == "t1"
    assert created["image_url"] == f"{DL_PREFIX}{media.r2_key}"
    assert created["image_url"] != media.public_url


async def test_threads_ghost_with_media_400s_before_any_http(client, db, user, monkeypatch):
    """A ghost post carrying media → 400 raised BEFORE the Threads client opens.
    No respx route is registered, so any escaped Graph API call fails the run."""
    from app.services import connectors

    async def _fresh(conn, db, **kwargs):
        return True

    monkeypatch.setattr("app.services.token_refresh.ensure_threads_token_fresh", _fresh)
    monkeypatch.setattr(
        "app.services.r2_storage.generate_presigned_get_url",
        lambda key, *a, **k: "x",
    )
    conn = make_threads_connection(db, user)
    post = make_post(db, user, status="scheduled", is_ghost=True)
    media = make_post_media(db, post, status="uploaded", media_type="image")

    with pytest.raises(HTTPException) as ei:
        await connectors.publish_to_threads(
            db, user.id, "hi", conn.id, media_ids=[media.id], is_ghost=True
        )

    assert ei.value.status_code == 400


# --------------------------------------------------------------------------- #
# Bluesky
# --------------------------------------------------------------------------- #
def _mock_bluesky(mock_http, monkeypatch, *, download_status=200, content=b"IMGBYTES"):
    """Arrange a Bluesky image publish up to — never past — the first PDS call.

    Only the presigned GET is routed: no PDS route exists, so the respx guard
    (`assert_all_mocked=True`) turns any uploadBlob/createRecord into a failure. That
    is what proves the post never went out text-only.
    """

    async def _fresh(connection, db, **kwargs):
        return True

    monkeypatch.setattr("app.services.token_refresh.ensure_bluesky_token_fresh", _fresh)
    monkeypatch.setattr(
        "app.services.r2_storage.generate_presigned_get_url",
        lambda key, *a, **k: f"{DL_PREFIX}{key}",
    )
    mock_http.get(url__startswith=DL_PREFIX).mock(
        return_value=httpx.Response(
            download_status, content=content if download_status == 200 else b""
        )
    )


async def test_bluesky_download_failure_aborts_rather_than_posting_text_only(client, db, user, mock_http, monkeypatch):
    """When an image's R2 download is not 200, Bluesky publish ABORTS with a
    retryable 502 instead of creating a text-only record and dropping the attachment
    a Bluesky post cannot be edited, so that loss is unrecoverable."""
    from app.services.bluesky.publish import publish_to_bluesky

    conn = make_bluesky_connection(db, user)
    post = make_post(db, user, status="scheduled")
    media = make_post_media(db, post, status="uploaded")
    _mock_bluesky(mock_http, monkeypatch, download_status=404)

    with pytest.raises(HTTPException) as ei:
        await publish_to_bluesky(db, user.id, "hi", conn.id, media_ids=[media.id])

    assert ei.value.status_code == 502  # transient → the publisher retries
    # The R2 read is the only thing that crossed the wire — no record was created.
    assert [str(c.request.url) for c in mock_http.calls] == [f"{DL_PREFIX}{media.r2_key}"]


async def test_bluesky_blob_upload_failure_aborts(client, db, user, mock_http, monkeypatch):
    """A non-2xx `com.atproto.repo.uploadBlob` (429/413/5xx from the PDS) aborts
    the publish with a retryable 502 rather than posting without that image."""
    from app.services.bluesky import publish as bluesky_publish

    conn = make_bluesky_connection(db, user)
    post = make_post(db, user, status="scheduled")
    media = make_post_media(db, post, status="uploaded")
    _mock_bluesky(mock_http, monkeypatch)

    # The blob upload lives in bluesky/publish_auth.py (it needs the session to
    # mark a refused grant expired); publish.py resolves it at call time.
    from app.services.bluesky import publish_auth

    async def _no_blob(connection, session, data, mime):
        return None

    monkeypatch.setattr(publish_auth, "upload_blob", _no_blob)

    with pytest.raises(HTTPException) as ei:
        await bluesky_publish.publish_to_bluesky(
            db, user.id, "hi", conn.id, media_ids=[media.id]
        )

    assert ei.value.status_code == 502
    assert [str(c.request.url) for c in mock_http.calls] == [f"{DL_PREFIX}{media.r2_key}"]


async def test_bluesky_undecodable_oversized_image_fails_permanently(client, db, user, mock_http, monkeypatch):
    """Bytes that are neither decodable nor under the 1 MB cap can never be made
    publishable, so the abort is a 400 — `publisher.is_client_error` treats that as
    permanent and tells the user in seconds instead of after two pointless retries."""
    from app.services.bluesky.publish import MAX_IMAGE_BYTES, publish_to_bluesky

    conn = make_bluesky_connection(db, user)
    post = make_post(db, user, status="scheduled")
    media = make_post_media(db, post, status="uploaded")
    _mock_bluesky(mock_http, monkeypatch, content=b"\x00" * (MAX_IMAGE_BYTES + 1))

    with pytest.raises(HTTPException) as ei:
        await publish_to_bluesky(db, user.id, "hi", conn.id, media_ids=[media.id])

    assert ei.value.status_code == 400
    assert [str(c.request.url) for c in mock_http.calls] == [f"{DL_PREFIX}{media.r2_key}"]


@pytest.mark.parametrize("platform", ["x", "threads", "bluesky"])
@pytest.mark.parametrize("unavailable", ["missing", "pending", "foreign"])
async def test_incomplete_explicit_media_never_reaches_provider(
    db, user, second_user, mock_http, monkeypatch, platform, unavailable,
):
    """An approved part's missing attachment is a refusal on every platform."""
    from uuid import uuid4

    factories = {
        "x": make_x_connection, "threads": make_threads_connection,
        "bluesky": make_bluesky_connection,
    }
    adapters = {
        "x": "app.services.x_connector",
        "threads": "app.services.connectors",
        "bluesky": "app.services.bluesky.publish",
    }
    import importlib

    connection = factories[platform](db, user)
    mine = make_post_media(db, make_post(db, user), status="uploaded")
    if unavailable == "missing":
        unavailable_id = uuid4()
    else:
        other = make_post_media(
            db, make_post(db, second_user if unavailable == "foreign" else user),
            status="uploaded" if unavailable == "foreign" else "pending",
        )
        unavailable_id = other.id

    async def fresh(connection, db, **kwargs):
        return True

    monkeypatch.setattr(
        f"app.services.token_refresh.ensure_{platform}_token_fresh", fresh,
    )
    send = getattr(importlib.import_module(adapters[platform]), f"publish_to_{platform}")
    with pytest.raises(HTTPException) as refused:
        await send(db, user.id, "approved text", connection.id,
                   media_ids=[mine.id, unavailable_id])
    assert refused.value.status_code == 400
    assert "nothing was posted" in refused.value.detail
    assert len(mock_http.calls) == 0
