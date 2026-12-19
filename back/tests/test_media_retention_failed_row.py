"""A failed delivery keeps its attachments, because the user can still re-arm it.

``failed`` was excluded from ``SCHEDULE_STATUSES_HOLDING_MEDIA`` on the grounds
that it is "terminal for delivery". It is not terminal for the *user*: Publish now
accepts a failed row, re-timing it in the composer resets it to pending, and the
post keeps its Scheduled card with both actions. So once ``expires_at`` passed,
the 10-minute sweep deleted the image from R2, and the re-armed publish then went
out text-only with no error and no warning — on Bluesky, unrecoverably.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import botocore.exceptions
import pytest

from app.config import settings
from app.services.media import SCHEDULE_STATUSES_HOLDING_MEDIA, cleanup_expired_media
from tests.factories import (
    make_post,
    make_post_media,
    make_scheduled_post,
    make_x_connection,
)
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration

HOUR = timedelta(hours=1)


def _exists(bucket, key: str) -> bool:
    try:
        bucket.head_object(Bucket=settings.r2_bucket_name, Key=key)
        return True
    except botocore.exceptions.ClientError:
        return False


def test_failed_is_a_holding_status():
    """Mirrors post_status.ACTIVE_STATUSES minus 'published': every row the user
    can still fire holds its media."""
    assert set(SCHEDULE_STATUSES_HOLDING_MEDIA) == {
        "pending", "publishing", "reminded", "failed",
    }


@pytest.mark.parametrize("row_status", ["failed", "pending", "publishing", "reminded"])
def test_expired_media_survives_a_re_armable_row(db, user, r2, row_status):  # noqa: F811
    now = datetime.now(timezone.utc)
    post = make_post(db, user, status="scheduled")
    media = make_post_media(db, post, status="uploaded", expires_at=now - HOUR)
    r2.put_object(Bucket=settings.r2_bucket_name, Key=media.r2_key, Body=b"x")
    conn = make_x_connection(db, user)
    make_scheduled_post(
        db, user, post, conn, scheduled_at=now - HOUR, status=row_status
    )

    cleanup_expired_media(db)

    db.refresh(media)
    assert media.status == "uploaded"
    assert _exists(r2, media.r2_key)


@pytest.mark.parametrize("row_status", ["published", "cancelled", "skipped"])
def test_settled_rows_still_release_their_media(db, user, r2, row_status):  # noqa: F811
    """The other half of the rule — settled rows must not pin blobs forever."""
    now = datetime.now(timezone.utc)
    post = make_post(db, user, status="scheduled")
    media = make_post_media(db, post, status="uploaded", expires_at=now - HOUR)
    r2.put_object(Bucket=settings.r2_bucket_name, Key=media.r2_key, Body=b"x")
    conn = make_x_connection(db, user)
    make_scheduled_post(
        db, user, post, conn, scheduled_at=now - HOUR, status=row_status
    )

    cleanup_expired_media(db)

    db.refresh(media)
    assert media.status == "removed"
