"""An X post may be media alone: POST /2/tweets takes ``media``
with no ``text``. The real ``delivery.publish_part`` → provider → connector path
on a real DB; only X's HTTP, the R2 presign and the download are faked.
"""

from __future__ import annotations

import io
import json

import httpx
import pytest
from fastapi import HTTPException

from app.services.publish.delivery import publish_part
from app.services.publish_media_meta import blank_root_allowed
from tests.factories import make_post, make_post_media, make_x_connection

pytestmark = pytest.mark.integration

DL_PREFIX = "https://r2.test/dl/"
X_UPLOAD = "https://api.x.com/2/media/upload"


def _png() -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (4, 3), "red").save(out, format="PNG")
    return out.getvalue()


@pytest.fixture()
def x_upload(mock_http, monkeypatch):
    monkeypatch.setattr(
        "app.services.r2_storage.generate_presigned_get_url",
        lambda key, *a, **k: f"{DL_PREFIX}{key}",
    )
    mock_http.get(url__startswith=DL_PREFIX).mock(return_value=httpx.Response(200, content=_png()))
    mock_http.post(f"{X_UPLOAD}/initialize").mock(return_value=httpx.Response(200, json={"data": {"id": "M1"}}))
    mock_http.post(url__regex=rf"{X_UPLOAD}/[^/]+/append").mock(return_value=httpx.Response(200))
    mock_http.post(url__regex=rf"{X_UPLOAD}/[^/]+/finalize").mock(return_value=httpx.Response(200, json={"data": {}}))
    return mock_http.post("https://api.x.com/2/tweets").mock(
        return_value=httpx.Response(201, json={"data": {"id": "tw1"}}),
    )


async def _send(db, conn, post, media_ids, text=""):
    return await publish_part(
        db, platform=conn.platform, user_id=conn.user_id, connection_id=conn.id,
        text=text, post_id=post.id, media_ids=media_ids, reply_to=None, is_first=True,
        finish_prepare=db.commit,
    )


async def test_x_image_only_post_sends_media_without_text(db, user, x_upload):
    conn = make_x_connection(db, user)
    post = make_post(db, user, status="scheduled", social_connection_id=conn.id, content="")
    media = make_post_media(db, post, mime_type="image/png")
    db.commit()

    assert blank_root_allowed(post, conn)
    await _send(db, conn, post, [media.id])

    body = json.loads(x_upload.calls[0].request.content)
    assert "text" not in body
    assert body["media"] == {"media_ids": ["M1"]}


async def test_x_blank_post_without_media_is_refused(db, user, x_upload):
    conn = make_x_connection(db, user)
    post = make_post(db, user, status="scheduled", social_connection_id=conn.id, content="")
    db.commit()

    with pytest.raises(HTTPException) as refused:
        await _send(db, conn, post, [], text="  ")

    assert refused.value.status_code == 400
    assert x_upload.call_count == 0
