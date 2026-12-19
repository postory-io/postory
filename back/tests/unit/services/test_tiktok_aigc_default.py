"""TikTok's review starts with "AI-generated content" on for an AI-made video.

``GET /api/posts/{post}/tiktok/{account}/preview`` answers ``defaults.is_aigc``: true when
the post's TikTok media holds a video whose library file came from AI video generation
(``media_assets.source = 'ai'``, a video mime); an uploaded video, an AI image or a file
with no library row starts it off. The creator still picks (the confirm takes their value).
"""

from __future__ import annotations

import uuid

import pytest

from app.models.media_asset import MediaAsset
from app.services.publish import tiktok_consent as consent
from tests.factories import make_connection, make_post, make_post_media, make_user

pytestmark = pytest.mark.db


def _asset(db, user, *, source: str, media_type: str, mime: str) -> MediaAsset:
    key = f"library/{uuid.uuid4()}"
    asset = MediaAsset(user_id=user.id, r2_key=key, public_url=f"https://cdn.test/{key}", media_type=media_type,
                       mime_type=mime, file_size=1000, file_name="clip", status="uploaded", source=source)
    db.add(asset)
    db.flush()
    return asset


def _post_with(db, user, *, source: str | None, media_type: str = "video", mime: str = "video/mp4"):
    post = make_post(db, user, content="a clip")
    asset = _asset(db, user, source=source, media_type=media_type, mime=mime) if source else None
    media = make_post_media(db, post, media_type=media_type, mime_type=mime,
                            asset_id=asset.id if asset else None, duration_seconds=4.0 if media_type == "video" else None)
    return post, media


@pytest.mark.parametrize(("source", "media_type", "mime", "expected"), [
    ("ai", "video", "video/mp4", True),
    ("upload", "video", "video/mp4", False),
    ("ai", "image", "image/png", False),
    (None, "video", "video/mp4", False),
])
def test_holds_ai_video(db, source, media_type, mime, expected):
    user = make_user(db)
    _, media = _post_with(db, user, source=source, media_type=media_type, mime=mime)
    assert consent.holds_ai_video(db, [media]) is expected


@pytest.mark.parametrize(("source", "expected"), [("ai", True), ("upload", False)])
async def test_the_preview_answers_the_default(db, monkeypatch, source, expected):
    from app.api.routes import posts_tiktok

    monkeypatch.setattr(posts_tiktok.plan_limits, "require_connection_active", lambda *a, **k: None)
    user = make_user(db)
    conn = make_connection(db, user, platform="tiktok", platform_username="creator", granted_scopes="video.upload")
    post, media = _post_with(db, user, source=source)
    db.commit()

    body = await posts_tiktok.preview(post.id, conn.id, user, db)

    assert [m["id"] for m in body["media"]] == [str(media.id)]
    assert body["defaults"] == {"is_aigc": expected}
