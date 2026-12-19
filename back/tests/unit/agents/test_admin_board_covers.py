"""An admin's read-only chat shows its YouTube cards' covers from the owner's library files.

A card reads its cover at ``GET /api/media-library/{id}``, an owner-only read, so the admin saw a video
frame instead (PROJECT signal admin-preview-youtube-cover-404). The session's GET, for a non-owner read
only, returns the owner's files the board names as a cover, read under the session owner.
"""
import uuid
from datetime import datetime, timezone

import pytest

from app.models.media_asset import MediaAsset
from app.schemas.session import SessionPost
from app.services.sessions.board_media import read_board_covers
from tests.factories import make_user
from tests.factories.adk_sessions import adk_text_event, fake_adk  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

NOW = datetime.now(timezone.utc)


def _asset(db, user, **kw):
    aid = uuid.uuid4()
    key = f"{user.id}/library/{aid}"
    row = MediaAsset(id=aid, user_id=user.id, r2_key=key, public_url=f"http://media/{key}", media_type="image",
                     mime_type="image/jpeg", file_size=10, file_name=f"{aid}.jpg", **kw)
    db.add(row)
    return row


def _post(settings):
    return SessionPost(id="p1", post="x", created_at=NOW, updated_at=NOW, per_connection_settings=settings)


def test_reads_only_the_owners_named_live_covers(db):
    owner, stranger = make_user(db), make_user(db)
    cover = _asset(db, owner)
    _asset(db, owner)  # the owner's file no post names
    gone = _asset(db, owner, deleted_at=NOW)
    foreign = _asset(db, stranger)
    db.commit()
    posts = [_post({"yt": {"thumbnail_media_id": str(cover.id)}, "yt2": {"thumbnail_media_id": str(gone.id)},
                    "yt3": {"thumbnail_media_id": str(foreign.id)}, "x": {"target": True},
                    "yt4": {"thumbnail_media_id": "junk"}})]
    out = read_board_covers(str(owner.id), posts)
    assert [(c.id, c.url, c.file_name) for c in out] == [(str(cover.id), cover.public_url, cover.file_name)]
    # Read as the stranger: only their own file, never the owner's.
    assert [c.id for c in read_board_covers(str(stranger.id), posts)] == [str(foreign.id)]
    assert read_board_covers(None, posts) == [] and read_board_covers(str(owner.id), [_post({})]) == []


