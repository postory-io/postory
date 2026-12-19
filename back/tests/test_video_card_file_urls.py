"""A chat video card's library and post photos keep their pictures (the viewer's Reference photos
showed empty boxes): ``video_offers._file_urls`` reads their addresses, the user's own files only."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.models.media_asset import MediaAsset
from app.services.sessions.video_offers import _file_urls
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
    )
    assert _file_urls(db, user.id, [row]) == {str(mila.id): mila.public_url, str(still.id): still.public_url}
