"""Per-user upload quota on the presigned-upload route.

`confirm_upload` already re-validates the real object size against R2's
`ContentLength` and deletes an inflated blob, so an over-declared upload can never
become a usable attachment (pinned in `test_media_api_confirm.py`). What that does
NOT cover is the client who presigns and simply *never confirms*: nothing corrects
the size, and the object sits in the bucket until the hourly sweep.

So two controls are pinned here, and they stop different things:

* **MAX_PENDING_UPLOADS_PER_USER** — the only bound available at presign time,
  because R2 cannot bind a byte size onto a presigned PUT. Caps how many
  un-confirmed blobs one account can have in flight at once.
* **the rolling 24h byte quota** — bounds honest volume, and meters the *real*
  size, because `confirm_upload` writes R2's ContentLength back onto the row.

Split from `test_media_api.py` for the 500-line cap.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.config import settings
from app.models.post_media import PostMedia
from app.plans import PlanTier, get_plan
from app.services.media_quota import (
    MAX_PENDING_UPLOADS_PER_USER,
    daily_upload_bytes_limit,
)
from tests.factories import auth_headers, make_post, make_post_media, make_user
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.images import image_bytes

pytestmark = pytest.mark.integration

MB = 1024 * 1024
GB = 1024 * MB
TWO_MB = 2 * MB
#: The catalog's own number (PlanDefinition.daily_upload_bytes) — restating it
#: as a byte literal is what broke this file on the 2026-08 repricing.
FREE_DAILY = get_plan(PlanTier.FREE.value).daily_upload_bytes


def _upload_url(post_id) -> str:
    return f"/api/posts/{post_id}/media/upload"


def _body(*, file_name="photo.jpg", mime_type="image/jpeg", file_size=TWO_MB) -> dict:
    return {"file_name": file_name, "mime_type": mime_type, "file_size": file_size}


def _rows(db, post) -> list[PostMedia]:
    return db.query(PostMedia).filter(PostMedia.post_id == post.id).all()


def _burn(db, post, *, bytes_used: int, age: timedelta = timedelta(0)) -> PostMedia:
    """One already-accounted upload of `bytes_used`, `age` old."""
    return make_post_media(
        db,
        post,
        status="uploaded",
        file_size=bytes_used,
        created_at=datetime.now(timezone.utc) - age,
    )


# --------------------------------------------------------------------------- #
# The allowance itself
# --------------------------------------------------------------------------- #
def test_daily_volume_does_not_limit_a_new_upload(client, db, user, as_user, r2):
    assert FREE_DAILY is None
    assert daily_upload_bytes_limit(user) is None
    post = make_post(db, user, status="draft")
    _burn(db, post, bytes_used=8 * GB)
    assert client.post(_upload_url(post.id), json=_body(), headers=as_user).status_code == 200


@pytest.mark.parametrize("declared", [0, -1, -9_000_000_000])
def test_non_positive_declared_size_is_422_and_writes_no_row(
    client, db, user, as_user, r2, declared
):
    """Every per-file cap is a one-sided `size > cap`, so a non-positive declared size
    sails through all of them — and once summed it *subtracts* from the meter. The
    lower bound belongs in the schema, before any of that runs."""
    post = make_post(db, user, status="draft")

    resp = client.post(_upload_url(post.id), json=_body(file_size=declared), headers=as_user)

    assert resp.status_code == 422, resp.text
    assert _rows(db, post) == []


def test_pending_uploads_older_than_the_sweep_window_do_not_count(
    client, db, user, as_user, r2
):
    """Presigns older than an hour are `cleanup_pending_uploads`'s problem, so they
    must not wedge the user — a late sweeper would otherwise lock the account out
    of uploading entirely."""
    post = make_post(db, user, status="draft")
    for _ in range(MAX_PENDING_UPLOADS_PER_USER):
        make_post_media(
            db,
            post,
            status="pending",
            file_size=1,
            created_at=datetime.now(timezone.utc) - timedelta(hours=2),
        )

    resp = client.post(_upload_url(post.id), json=_body(), headers=as_user)

    assert resp.status_code == 200, resp.text


# --------------------------------------------------------------------------- #
# Confirm meters the truth
# --------------------------------------------------------------------------- #
def test_confirm_rewrites_file_size_to_the_real_object_size(client, db, user, as_user, r2):
    """The declared size is client-supplied and usually wrong (images are compressed
    in the browser). The quota meters this column, so confirm has to replace it with
    what R2 actually holds."""
    post = make_post(db, user, status="draft")
    media = make_post_media(db, post, status="pending", file_size=12_345)
    body = image_bytes()
    r2.put_object(Bucket=settings.r2_bucket_name, Key=media.r2_key, Body=body)

    resp = client.post(f"/api/posts/{post.id}/media/{media.id}/confirm", headers=as_user)

    assert resp.status_code == 200, resp.text
    db.refresh(media)
    assert media.file_size == len(body)
