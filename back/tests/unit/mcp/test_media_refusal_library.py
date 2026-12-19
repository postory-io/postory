"""A refused attachment's library file goes with it, and only that file.

Every confirmed file is linked into the user's media library
(``media.confirm_upload``). When the network then refuses it, ``compensate``
undoes the row and the library file that confirm made — so a refused file
takes no library room — while a file the user had before is never touched.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.models.media_asset import MediaAsset
from app.services.posts.media_claim import _discard_new_library_file
from tests.factories import make_post, make_post_media, make_user
from tests.unit.mcp._media_support import make_asset, store  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db


def _now():  # read in the test: a long run is minutes past its collection
    return datetime.now(timezone.utc)


def _live(db, asset) -> bool:
    db.expire_all()
    return db.get(MediaAsset, asset.id).deleted_at is None


def test_the_file_this_confirm_made_is_removed(db, store):
    user = make_user(db)
    asset = make_asset(db, user, store, keep_in_library=False)
    db.commit()

    _discard_new_library_file(db, user.id, asset.id, _now() - timedelta(seconds=5))

    assert not _live(db, asset) and asset.r2_key not in store["library"]


@pytest.mark.parametrize("case", ["made_before_the_row", "saved_on_purpose", "on_another_post"])
def test_a_file_the_user_had_is_kept(db, store, case):
    user = make_user(db)
    asset = make_asset(db, user, store, keep_in_library=case == "saved_on_purpose",
                       age_s=600 if case == "made_before_the_row" else 0)
    if case == "on_another_post":
        make_post_media(db, make_post(db, user), asset_id=asset.id, r2_key=asset.r2_key)
    db.commit()

    _discard_new_library_file(db, user.id, asset.id, _now() - timedelta(seconds=60))

    assert _live(db, asset) and asset.r2_key in store["library"]
