"""X takes up to 20 photos in one post: they upload a few at a time, keep the
post's order, and one that fails stops the post."""

import asyncio
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from app.services import x_connector_publish as publish


@pytest.fixture
def photos(monkeypatch, mock_http):
    mock_http.get(url__startswith="https://r2.test/").mock(
        side_effect=lambda request: httpx.Response(200, content=request.url.path[1:].encode()))
    monkeypatch.setattr("app.services.r2_storage.generate_presigned_get_url", lambda key: f"https://r2.test/{key}")
    return [SimpleNamespace(id=i, r2_key=f"p{i}", mime_type="image/jpeg", media_type="image",
                            alt_text="words" if i == 7 else None) for i in range(20)]


async def test_twenty_photos_keep_their_order_and_upload_a_few_at_once(photos, monkeypatch):
    running, most, alts = 0, 0, []

    async def upload(_client, _token, data, _mime):
        nonlocal running, most
        running += 1
        most = max(most, running)
        await asyncio.sleep(0.001 * (20 - int(data[1:])))  # a later photo is quicker: order must not follow it
        running -= 1
        return f"x-{data.decode()}"

    async def alt(_client, _token, mid, text):
        alts.append((mid, text))

    monkeypatch.setattr(publish, "_upload_image_to_x", upload)
    monkeypatch.setattr(publish, "_set_x_alt_text", alt)
    async with httpx.AsyncClient() as client:
        ids = await publish._upload_all(client, "tok", photos)
    assert ids == [f"x-p{i}" for i in range(20)]
    assert most == publish.UPLOADS_AT_ONCE and alts == [("x-p7", "words")]


async def test_one_refused_photo_stops_the_rest_and_raises_its_own_error(photos, monkeypatch):
    started = []

    async def upload(_client, _token, data, _mime):
        started.append(data)
        if data == b"p1":
            raise HTTPException(status_code=401, detail="dead grant")
        await asyncio.sleep(30)

    monkeypatch.setattr(publish, "_upload_image_to_x", upload)
    async with httpx.AsyncClient() as client:
        with pytest.raises(HTTPException) as refused:
            await asyncio.wait_for(publish._upload_all(client, "tok", photos), timeout=5)
    assert refused.value.status_code == 401 and len(started) <= publish.UPLOADS_AT_ONCE + 1


# ─── A video: read and sent range by range ─────────────────


@pytest.fixture
def video(monkeypatch, mock_http):
    """A 20-byte video in 4-byte segments; X's calls recorded, ``state['append']`` answers each APPEND."""
    body = bytes(range(20))
    state = {"segments": {}, "ranges": [], "running": 0, "most": 0, "append": lambda segment, tries: 204, "tries": {}}

    def download(request):
        start, end = (int(n) for n in request.headers["Range"].removeprefix("bytes=").split("-"))
        state["ranges"].append((start, end))
        return httpx.Response(206, content=body[start:end + 1])

    async def append(request):
        form = request.read()
        segment = int(form.split(b'name="segment_index"\r\n\r\n')[1].split(b"\r\n")[0])
        chunk = form.split(b"application/octet-stream\r\n\r\n")[1].rsplit(b"\r\n--", 1)[0]
        state["tries"][segment] = state["tries"].get(segment, 0) + 1
        state["running"] += 1
        state["most"] = max(state["most"], state["running"])
        await asyncio.sleep(0.002)
        state["running"] -= 1
        code = state["append"](segment, state["tries"][segment])
        if code == 204:
            state["segments"][segment] = chunk
        return httpx.Response(code)

    api = "https://api.x.com/2/media/upload"
    mock_http.get(url__startswith="https://r2.test/").mock(side_effect=download)
    mock_http.post(f"{api}/initialize").respond(200, json={"data": {"id": "v1"}})
    mock_http.post(f"{api}/v1/append").mock(side_effect=append)
    state["finalize"] = mock_http.post(f"{api}/v1/finalize").respond(200, json={"data": {"id": "v1"}})
    monkeypatch.setattr("app.services.r2_storage.generate_presigned_get_url", lambda key: f"https://r2.test/{key}")
    monkeypatch.setattr("app.services.x_connector_media.VIDEO_SEGMENT_BYTES", 4)
    monkeypatch.setattr("app.services.x_connector_media.VIDEO_SEGMENTS_AT_ONCE", 3)
    real_sleep = asyncio.sleep
    monkeypatch.setattr("app.services.x_connector_media.asyncio.sleep", lambda s: real_sleep(0))
    state["body"] = body
    state["item"] = SimpleNamespace(id=1, r2_key="v", mime_type="video/mp4", media_type="video",
                                    file_size=len(body), alt_text=None)
    return state


async def _send(state):
    async with httpx.AsyncClient() as client:
        return await publish._upload_all(client, "tok", [state["item"]])


async def test_a_video_goes_up_whole_in_ranges_a_few_at_once(video):
    assert await _send(video) == ["v1"]
    assert b"".join(video["segments"][i] for i in range(5)) == video["body"]
    assert sorted(video["ranges"]) == [(0, 3), (4, 7), (8, 11), (12, 15), (16, 19)]
    assert video["most"] <= 3


async def test_a_segment_x_dropped_is_sent_again_alone(video):
    video["append"] = lambda segment, tries: 503 if segment == 2 and tries == 1 else 204
    assert await _send(video) == ["v1"]
    assert b"".join(video["segments"][i] for i in range(5)) == video["body"]
    assert video["tries"] == {0: 1, 1: 1, 2: 2, 3: 1, 4: 1} and len(video["ranges"]) == 5


@pytest.mark.parametrize("code, raised, tries", [(503, 502, 3), (400, 502, 1), (401, 401, 1)])
async def test_a_segment_x_keeps_refusing_stops_the_video(video, code, raised, tries):
    video["append"] = lambda segment, _tries: code if segment == 1 else 204
    with pytest.raises(HTTPException) as refused:
        await _send(video)
    assert refused.value.status_code == raised and video["tries"][1] == tries
    assert not video["finalize"].called
