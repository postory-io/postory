"""X's longest video follows the account's subscription: 20 minutes, 6 hours with Premium."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.services.networks.x import PROVIDER as X

MINUTE = 60


@pytest.mark.parametrize("subscription, verified, seconds, limit", [
    ("None", "none", 20 * MINUTE, None),
    ("None", "none", 20 * MINUTE + 1, 20 * MINUTE),
    ("Premium", "blue", 21 * MINUTE, None),
    ("Basic", "none", 21 * MINUTE, None),
    (None, "none", 21 * MINUTE, None),  # not read yet: never refused on a guess
    (None, "none", 361 * MINUTE, 360 * MINUTE),
    ("None", "none", None, None),  # a length we could not read
])
def test_the_longest_video_is_the_accounts_own(subscription, verified, seconds, limit):
    connection = SimpleNamespace(id=uuid4(), platform="x", subscription_type=subscription, verified_type=verified)
    post = SimpleNamespace(id=uuid4(), per_connection_settings=None, is_thread=True)
    video = SimpleNamespace(media_type="video", mime_type="video/mp4", duration_seconds=seconds)
    issues = X.post_media_issues(post, connection, [[], [video]])
    assert [(i.field, i.code, i.fields["max_seconds"]) for i in issues] == (
        [("media.parts[1]", "video_too_long", limit)] if limit else [])
