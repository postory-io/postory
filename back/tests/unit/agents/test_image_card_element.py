"""An image card whose chat photo is already a file of one of the user's elements names that element, so the card
offers Edit element in place of Add as element ("…")."""

from __future__ import annotations

import pytest

from app.models.element import Element
from app.services.sessions.image_offers import _in_elements
from tests.factories import make_user
from tests.unit.images.test_image_photos_and_chat import _chat_photo
from tests.unit.mcp._media_support import make_asset

pytestmark = pytest.mark.db


def test_a_saved_photo_names_its_element_and_an_unsaved_or_foreign_one_none(db):
    user, other = make_user(db), make_user(db)
    saved, unsaved, elsewhere = (_chat_photo(db, user, {}) for _ in range(3))
    asset, lone = make_asset(db, user), make_asset(db, user)
    saved.source_asset_id, unsaved.source_asset_id = asset.id, None
    elsewhere.source_asset_id = lone.id  # in Media, in no element
    first = Element(user_id=user.id, name="Mia", slug="mia", text="", asset_ids=["x", str(asset.id)], order=0)
    second = Element(user_id=user.id, name="Mia 2", slug="mia-2", text="", asset_ids=[str(asset.id)], order=1)
    theirs = Element(user_id=other.id, name="Lone", slug="lone", text="", asset_ids=[str(lone.id)], order=0)
    db.add_all([first, second, theirs])
    db.commit()

    found = _in_elements(db, user.id, [saved.id, unsaved.id, elsewhere.id])

    assert found == {str(saved.id): {"id": str(first.id), "slug": "mia", "name": "Mia"}}
    assert _in_elements(db, user.id, []) == {}
