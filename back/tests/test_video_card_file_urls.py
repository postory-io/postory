"""A chat video card's library and post photos keep their pictures (the viewer's Reference photos
showed empty boxes): ``video_offers._file_urls`` reads their addresses, the user's own files only."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.models.media_asset import MediaAsset
from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
from app.schemas.session import ActionCard, ChatMessage
from app.services.sessions.video_offers import _file_urls, apply, read
from tests.factories import make_post
from tests.factories.posts import make_post_media
from tests.factories.users import make_user

pytestmark = pytest.mark.db


def _asset(db, user_id) -> MediaAsset:
    row = MediaAsset(id=uuid.uuid4(), user_id=user_id, r2_key=f"{user_id}/library/{uuid.uuid4()}.jpg",
                     public_url=f"https://cdn.test.postory/{uuid.uuid4()}.jpg", file_size=10, status="uploaded",
                     keep_in_library=True, source="upload", media_type="image", mime_type="image/jpeg",
                     file_name="mila.jpg")
    db.add(row)
    db.commit()
    return row


def test_library_and_post_photos_get_their_urls_and_another_users_none(db):
    user, other = make_user(db), make_user(db)
    mila, theirs = _asset(db, user.id), _asset(db, other.id)
    still = make_post_media(db, make_post(db, user))
    row = SimpleNamespace(
        start_ref={"kind": "post_media", "id": str(still.id)}, end_ref=None,
        reference_photos=[{"kind": "library", "id": str(mila.id)}, {"kind": "library", "id": str(theirs.id)},
                          {"kind": "chat_photo", "id": str(uuid.uuid4())}, {"kind": "library", "id": "not-an-id"}],
        reference_videos=None, reference_audios=[],
    )
    assert _file_urls(db, user.id, [row]) == {str(mila.id): mila.public_url, str(still.id): still.public_url}


def test_a_card_not_started_yet_plays_the_clip_it_follows(db):
    """The clip a copy follows was only a film icon: its address is read before anything is made, a gone one's none."""
    user = make_user(db)
    clip = _asset(db, user.id)
    offer = {"kind": "video_offer", "offer_id": str(uuid.uuid4()), "video": {
        "model": "m", "aspect": "9:16", "duration_s": 5, "resolution": "480p",
        "reference_videos": [{"kind": "library", "id": str(clip.id), "seconds": 5.0},
                             {"kind": "chat_video", "id": str(uuid.uuid4()), "n": 2}]}}
    reads = read({"_user_id": str(user.id), ACTION_CARDS_LOG_KEY: [{"cards": [offer]}]})
    message = ChatMessage(type="agent", timestamp="2026-12-27T10:00:00Z", role="assistant", content="", cards=[ActionCard(**offer)])
    [shown] = apply([message], reads)
    assert [r.url for r in shown.cards[0].video.reference_videos] == [clip.public_url, None]
