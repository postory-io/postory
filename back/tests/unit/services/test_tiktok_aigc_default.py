"""TikTok's AI-generated label goes on by itself for an AI-made video.

``tiktok_delivery.holds_ai_video``: a video whose library file came from AI video generation
(``media_assets.source = 'ai'``, a video mime); an uploaded video, an AI image or a file with no
library row leaves it off. The owner's own choice wins either way (``resolve``).
"""

from __future__ import annotations

import uuid

import pytest

from app.models.media_asset import MediaAsset
from app.services.publish import tiktok_delivery
from tests.factories import make_post, make_post_media, make_user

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
    assert tiktok_delivery.holds_ai_video(db, [media]) is expected


@pytest.mark.parametrize(("chosen", "ai_video", "sent"), [
    (None, True, True), (None, False, False), (False, True, False), (True, False, True)])
def test_the_owners_choice_wins(chosen, ai_video, sent):
    from types import SimpleNamespace

    from app.services.networks.settings_models import TikTokSettings

    options = tiktok_delivery.resolve(
        TikTokSettings(post_mode="MEDIA_UPLOAD", is_aigc=chosen),
        [SimpleNamespace(media_type="video", duration_seconds=4.0)], {}, ["video.upload"], ai_video=ai_video)
    assert options.is_aigc is sent
