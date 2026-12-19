"""The chat puts a library audio file on a board post under the network's audio rule
(task T2): onto a Mastodon post it is attached with its length, onto an
X post it is refused in the rule's own words, nothing attached."""

from __future__ import annotations

import uuid

import pytest

from app.models.media_asset import MediaAsset
from app.models.post_media import PostMedia
from tests.factories import make_post
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration


def _audio(db, user) -> MediaAsset:
    asset = MediaAsset(id=uuid.uuid4(), user_id=user.id, r2_key=f"{user.id}/library/intro.mp3", public_url="",
                       media_type="audio", mime_type="audio/mpeg", file_size=48_000, file_name="Intro take.mp3",
                       duration_seconds=42.0, status="uploaded", keep_in_library=True, source="upload")
    db.add(asset)
    db.commit()
    return asset


def _attach(user, post, asset, platform: str):
    from app.agents.graph.pipeline.post_library import _attach

    board_post = {"id": "board-1", "saved_draft_id": str(post.id)}
    return _attach(str(user.id), {}, board_post, [(1, str(asset.id))], "post 1", [(platform, None)],
                   {1: asset.file_name})


def test_a_library_audio_goes_on_a_mastodon_post_with_its_length(db, user, r2):
    asset = _audio(db, user)
    post = make_post(db, user, status="draft")
    db.commit()

    card_id, created, added, already, lines = _attach(user, post, asset, "mastodon")

    assert (card_id, created, added, already, lines) == (str(post.id), False, [1], [], [])
    db.expire_all()
    row = db.query(PostMedia).filter(PostMedia.post_id == post.id).one()
    assert (row.media_type, row.asset_id, row.duration_seconds) == ("audio", asset.id, pytest.approx(42.0))


def test_a_library_audio_on_an_x_post_is_refused_in_the_rules_words(db, user, r2):
    asset = _audio(db, user)
    post = make_post(db, user, status="draft")
    db.commit()

    _card, _created, added, _already, lines = _attach(user, post, asset, "x")

    assert added == []
    assert lines == ['"Intro take.mp3" wasn\'t added: X does not take audio files. Audio goes to: Mastodon, Telegram.']
    db.expire_all()
    assert db.query(PostMedia).filter(PostMedia.post_id == post.id).count() == 0
