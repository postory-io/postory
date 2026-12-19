"""`publish_to_threads` media & carousel paths.

Media publishing on Threads is a create → poll → publish dance, and a carousel
is N item containers polled individually then a parent CAROUSEL container. The
rules that must hold: media urls are always the **presigned** GET url (Meta
blocks r2.dev public urls), a media-processing ERROR aborts before publish, the
carousel children are comma-joined **in the caller's order**, and the per-part
`media_ids` are filtered by owner (never attach another user's image) and honour
the given order, not the table order.

Boundary: real `publish_to_threads` + DB. graph.threads.net via respx, the R2
presigner patched to a deterministic url, token-freshness stubbed, sleeps instant.
"""

from __future__ import annotations

import asyncio
import re
from urllib.parse import parse_qs

import pytest
from fastapi import HTTPException

from app.services.connectors import publish_to_threads
from tests.factories import make_post, make_post_media, make_threads_connection, make_user
from tests.support.fakes.http import THREADS_GRAPH_HOST, mock_json, mock_threads_graph

UID = "tuid"


@pytest.fixture()
def owner(db):
    user = make_user(db, plan="pro")
    conn = make_threads_connection(db, user, platform_user_id=UID, reply_permission=True)
    return user, conn


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    async def _fresh(connection, db, **kwargs):
        return True

    async def _no_sleep(*a, **k):
        pass

    monkeypatch.setattr("app.services.token_refresh.ensure_threads_token_fresh", _fresh)
    monkeypatch.setattr("app.services.r2_storage.generate_presigned_get_url", lambda key: f"https://signed.example/{key}")
    monkeypatch.setattr(asyncio, "sleep", _no_sleep)


def _form(request) -> dict:
    return {k: v[0] for k, v in parse_qs(request.content.decode()).items()}


def _container(mock_http, side_effect=None, resp_id="cid-1"):
    route = mock_threads_graph(mock_http, f"/v1.0/{UID}/threads", {"id": resp_id}, method="POST")
    if side_effect is not None:
        route.mock(side_effect=side_effect)
    return route


def _publish(mock_http):
    return mock_threads_graph(mock_http, f"/v1.0/{UID}/threads_publish", {"id": "th-1"}, method="POST")


def _permalink(mock_http):
    return mock_threads_graph(mock_http, "/v1.0/th-1", {"permalink": "https://threads.net/p/th-1"})


def _status_finished(mock_http, ids, status="FINISHED"):
    pattern = "^/v1\\.0/(" + "|".join(re.escape(i) for i in ids) + ")$"
    return mock_json(mock_http, host=THREADS_GRAPH_HOST, path_regex=pattern, method="GET", json={"status": status})


# ─── single image + errors ───────────────────────────────────────────────────


async def test_single_image_uses_presigned_url(owner, db, mock_http):
    """A single image → IMAGE container carrying the PRESIGNED url, polled to FINISHED."""
    user, conn = owner
    post = make_post(db, user)
    img = make_post_media(db, post, media_type="image", r2_key="k1")
    c = _container(mock_http)
    _status_finished(mock_http, ["cid-1"])
    _publish(mock_http)
    _permalink(mock_http)

    await publish_to_threads(db, user.id, "hi", conn.id, media_ids=[img.id])
    body = _form(c.calls.last.request)
    assert body["media_type"] == "IMAGE"
    assert body["image_url"] == "https://signed.example/k1"  # never the r2.dev public url


async def test_a_video_is_made_fast_start_before_threads_fetches_it(owner, db, mock_http, monkeypatch):
    """A video goes through ``ensure_faststart`` before its container is asked for —
    Threads refuses one whose moov sits at its end."""
    from app.services import media_video

    user, conn = owner
    post = make_post(db, user)
    video = make_post_media(db, post, media_type="video", r2_key="v1")
    c = _container(mock_http)
    _status_finished(mock_http, ["cid-1"])
    _publish(mock_http)
    _permalink(mock_http)
    seen = []
    monkeypatch.setattr(media_video, "ensure_faststart", lambda media_id, key: seen.append((media_id, key, c.called)))

    await publish_to_threads(db, user.id, "hi", conn.id, media_ids=[video.id])
    assert seen == [(video.id, "v1", False)]
    assert _form(c.calls.last.request)["media_type"] == "VIDEO"


async def test_media_processing_error_aborts_before_publish(owner, db, mock_http):
    """A media status of ERROR → a terminal 422 and threads_publish is never called."""
    user, conn = owner
    post = make_post(db, user)
    img = make_post_media(db, post, media_type="image", r2_key="k1")
    _container(mock_http)
    _status_finished(mock_http, ["cid-1"], status="ERROR")
    pub = _publish(mock_http)

    with pytest.raises(HTTPException) as exc:
        await publish_to_threads(db, user.id, "hi", conn.id, media_ids=[img.id])
    assert exc.value.status_code == 422
    assert pub.called is False


async def test_ghost_with_media_rejected(owner, db, mock_http):
    """A ghost post with media → 400 'text-only', before any container is created."""
    user, conn = owner
    post = make_post(db, user)
    img = make_post_media(db, post, media_type="image", r2_key="k1")
    c = _container(mock_http)

    with pytest.raises(HTTPException) as exc:
        await publish_to_threads(db, user.id, "hi", conn.id, media_ids=[img.id], is_ghost=True)
    assert exc.value.status_code == 400
    assert c.called is False


# ─── carousel ────────────────────────────────────────────────────────────────


async def test_carousel_children_joined_in_order(owner, db, mock_http):
    """3 media → 3 is_carousel_item containers, each polled, then a parent CAROUSEL with children in order."""
    import httpx

    user, conn = owner
    post = make_post(db, user)
    imgs = [make_post_media(db, post, media_type="image", r2_key=f"k{i}", position=i) for i in range(3)]
    c = _container(
        mock_http,
        side_effect=[
            httpx.Response(200, json={"id": "item-0"}),
            httpx.Response(200, json={"id": "item-1"}),
            httpx.Response(200, json={"id": "item-2"}),
            httpx.Response(200, json={"id": "car-1"}),
        ],
    )
    _status_finished(mock_http, ["item-0", "item-1", "item-2", "car-1"])
    _publish(mock_http)
    _permalink(mock_http)

    await publish_to_threads(db, user.id, "hi", conn.id, media_ids=[m.id for m in imgs])

    item_bodies = [_form(call.request) for call in c.calls[:3]]
    assert all(b["is_carousel_item"] == "true" for b in item_bodies)
    parent = _form(c.calls[3].request)
    assert parent["media_type"] == "CAROUSEL"
    assert parent["children"] == "item-0,item-1,item-2"


async def test_carousel_item_failure_aborts(owner, db, mock_http):
    """An item container 400 → 502; the parent container and publish are never called."""
    import httpx

    user, conn = owner
    post = make_post(db, user)
    imgs = [make_post_media(db, post, media_type="image", r2_key=f"k{i}", position=i) for i in range(3)]
    c = _container(
        mock_http,
        side_effect=[
            httpx.Response(200, json={"id": "item-0"}),
            httpx.Response(400, json={"error": {"code": 100, "message": "bad"}}),
        ],
    )
    _status_finished(mock_http, ["item-0"])
    pub = _publish(mock_http)

    with pytest.raises(HTTPException) as exc:
        await publish_to_threads(db, user.id, "hi", conn.id, media_ids=[m.id for m in imgs])
    assert exc.value.status_code == 502
    assert c.call_count == 2   # stopped at the failing item — no parent CAROUSEL create
    assert pub.called is False


# ─── media_ids ordering + owner filter ───────────────────────────────────────


async def test_media_ids_honour_given_order(owner, db, mock_http):
    """Containers are created in the media_ids order given, not the table position order."""
    import httpx

    user, conn = owner
    post = make_post(db, user)
    m0 = make_post_media(db, post, media_type="image", r2_key="k0", position=0)
    m1 = make_post_media(db, post, media_type="image", r2_key="k1", position=1)
    m2 = make_post_media(db, post, media_type="image", r2_key="k2", position=2)
    c = _container(
        mock_http,
        side_effect=[httpx.Response(200, json={"id": f"item-{i}"}) for i in range(3)]
        + [httpx.Response(200, json={"id": "car-1"})],
    )
    _status_finished(mock_http, ["item-0", "item-1", "item-2", "car-1"])
    _publish(mock_http)
    _permalink(mock_http)

    # given order is m2, m0, m1 — deliberately not position order
    await publish_to_threads(db, user.id, "hi", conn.id, media_ids=[m2.id, m0.id, m1.id])

    urls = [_form(call.request).get("image_url") for call in c.calls[:3]]
    assert urls == ["https://signed.example/k2", "https://signed.example/k0", "https://signed.example/k1"]


async def test_media_ids_cross_tenant_item_refuses_entire_send(owner, db, mock_http):
    """An incomplete attachment set never publishes a different approved version."""
    user, conn = owner
    mine = make_post_media(db, make_post(db, user), media_type="image", r2_key="mine")
    other = make_user(db, plan="pro")
    theirs = make_post_media(db, make_post(db, other), media_type="image", r2_key="theirs")
    with pytest.raises(HTTPException) as caught:
        await publish_to_threads(db, user.id, "hi", conn.id, media_ids=[mine.id, theirs.id])

    assert caught.value.status_code == 400
    assert "nothing was posted" in caught.value.detail
    assert len(mock_http.calls) == 0


# ─── carousel children polled together ──────────────────────


def _slow_children(mock_http, ids, polls_to_finish, error_id=None):
    """Each child answers IN_PROGRESS until its ``polls_to_finish``-th GET, then FINISHED
    (``error_id`` answers ERROR on that poll); any other id is FINISHED at once."""
    import httpx

    seen: dict[str, int] = {}

    def _answer(request):
        cid = request.url.path.rsplit("/", 1)[-1]
        seen[cid] = seen.get(cid, 0) + 1
        if cid in ids and seen[cid] < polls_to_finish:
            return httpx.Response(200, json={"status": "IN_PROGRESS"})
        if cid == error_id:
            return httpx.Response(200, json={"status": "ERROR", "error_message": "FAILED_PROCESSING_VIDEO"})
        return httpx.Response(200, json={"status": "FINISHED"})

    route = mock_json(mock_http, host=THREADS_GRAPH_HOST, path_regex=r"^/v1\.0/(item|car)-[0-9]+$", method="GET")
    route.mock(side_effect=_answer)
    return seen


async def test_carousel_children_polled_together(owner, db, mock_http, monkeypatch):
    """10 children each needing 7 polls finish in ~7 poll rounds (time ≈ the slowest
    child, not the sum of all), every child is created before polling, and the parent gets
    the children in media order."""
    import httpx

    user, conn = owner
    post = make_post(db, user)
    imgs = [make_post_media(db, post, media_type="image", r2_key=f"k{i}", position=i) for i in range(10)]
    ids = [f"item-{i}" for i in range(10)]
    sleeps: list[float] = []

    async def _count_sleep(seconds, *a, **k):
        sleeps.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", _count_sleep)
    c = _container(
        mock_http,
        side_effect=[httpx.Response(200, json={"id": i}) for i in ids] + [httpx.Response(200, json={"id": "car-1"})],
    )
    seen = _slow_children(mock_http, ids, polls_to_finish=7)
    _publish(mock_http)
    _permalink(mock_http)

    await publish_to_threads(db, user.id, "hi", conn.id, media_ids=[m.id for m in imgs])

    assert len(sleeps) == 7 + 1          # 7 rounds for all children + 1 for the parent (was 70 + 1)
    assert all(seen[i] == 7 for i in ids)
    parent = _form(c.calls[10].request)
    assert parent["media_type"] == "CAROUSEL"
    assert parent["children"] == ",".join(ids)
    assert [_form(call.request)["image_url"] for call in c.calls[:10]] == [
        f"https://signed.example/k{i}" for i in range(10)
    ]


async def test_carousel_child_error_raises_422(owner, db, mock_http):
    """A child answering ERROR while polled together → the same terminal 422; no parent, no publish."""
    import httpx

    user, conn = owner
    post = make_post(db, user)
    imgs = [make_post_media(db, post, media_type="video", r2_key=f"k{i}", position=i) for i in range(3)]
    ids = [f"item-{i}" for i in range(3)]
    c = _container(mock_http, side_effect=[httpx.Response(200, json={"id": i}) for i in ids])
    _slow_children(mock_http, ids, polls_to_finish=3, error_id="item-1")
    pub = _publish(mock_http)

    with pytest.raises(HTTPException) as exc:
        await publish_to_threads(db, user.id, "hi", conn.id, media_ids=[m.id for m in imgs])
    assert exc.value.status_code == 422
    assert "could not process the video" in exc.value.detail
    assert c.call_count == 3              # all children created, the parent CAROUSEL never
    assert pub.called is False
