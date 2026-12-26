"""moto-backed fake for Cloudflare R2 (``app.services.r2_storage``).

Usage
-----
::

    from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)

    def test_upload(r2):
        r2_storage.upload_bytes("posts/1/a.png", b"data", "image/png")
        assert r2_storage.head_object("posts/1/a.png") is not None
        assert r2.get_object(Bucket=MEDIA_BUCKET, Key="posts/1/a.png")["Body"].read() == b"data"

Why the client is injected instead of just wrapping ``mock_aws()``
------------------------------------------------------------------
The real :func:`app.services.r2_storage.get_r2_client` builds its boto3 client with
``endpoint_url=https://<account>.r2.cloudflarestorage.com``. moto matches requests
against **AWS** URL patterns, so that host matches nothing, the request is passed
through, and the test hits the real network. This fixture therefore builds a moto-native
S3 client (no ``endpoint_url``, ``us-east-1``, still ``s3v4``) and monkeypatches it over
``r2_storage.get_r2_client``. Every helper in ``r2_storage`` resolves that name at call
time through the module global, and nothing outside that module imports it, so all call
sites are covered.

CRITICAL — the lru_cache
------------------------
``get_r2_client`` is ``@lru_cache``'d. Its cache is cleared on fixture **entry** (so a
client cached by an earlier test cannot be reused) and on fixture **exit** (so the moto
client — or a real one built by code that ran during the test — cannot leak into the next
test, where moto is no longer active and the socket would be real).

Presigned URLs: assert on SHAPE, not host
-----------------------------------------
moto's endpoint is not R2's. A presigned URL from this fake looks like::

    https://postory-media.s3.amazonaws.com/posts/1/a.png?X-Amz-Algorithm=...&X-Amz-Signature=...

while production R2 returns::

    https://<account>.r2.cloudflarestorage.com/postory-media/posts/1/a.png?X-Amz-...

Assert on the parts that are ours — the key in the path, and the presence/value of the
``X-Amz-*`` query params (``X-Amz-Expires`` for the TTL, ``X-Amz-Signature`` for signing,
``X-Amz-Credential``) — never on the host or on the full URL string.
"""

from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache
from typing import Any, TypeAlias

import boto3
import pytest
from botocore.config import Config
from moto import mock_aws

from app.config import settings
from app.services import r2_storage

# boto3 is untyped without mypy_boto3_s3 (not a dependency here).
S3Client: TypeAlias = Any

__all__ = [
    "FAKE_ACCESS_KEY_ID",
    "FAKE_ACCOUNT_ID",
    "FAKE_PUBLIC_URL",
    "FAKE_SECRET_ACCESS_KEY",
    "MOTO_REGION",
    "S3Client",
    "bucket_names",
    "r2",
]

#: Credentials handed to both the fake settings and the moto client. Deliberately not
#: real, and exported so a test can assert on what a signed URL was credentialed with.
FAKE_ACCOUNT_ID = "fake-r2-account"
FAKE_ACCESS_KEY_ID = "testing"
FAKE_SECRET_ACCESS_KEY = "testing"

#: Public CDN base used by media/support/KB URL builders. Set so those code paths are
#: deterministic instead of falling back to "" (their behaviour when it is unset).
FAKE_PUBLIC_URL = "https://media.r2.test"

#: moto is happiest on a real AWS region; R2's "auto" is not one.
MOTO_REGION = "us-east-1"


def bucket_names() -> tuple[str, ...]:
    """Every bucket the backend addresses, read live off ``settings``.

    ``r2_storage`` helpers take an optional ``bucket=`` override (DB dumps), so both are
    created up front — otherwise those paths raise ``NoSuchBucket`` for reasons that have
    nothing to do with the test.
    """
    backups = getattr(settings, "r2_backups_bucket_name", None)  # the cloud edition's
    return tuple(name for name in (settings.r2_bucket_name, backups) if name)


@lru_cache
def _moto_client() -> S3Client:
    """One client for the process: moto answers it afresh inside each ``mock_aws()``, while building one
    lists and parses botocore's service files (~0.3 s of every test here)."""
    return boto3.session.Session().client(
        "s3",
        aws_access_key_id=FAKE_ACCESS_KEY_ID,
        aws_secret_access_key=FAKE_SECRET_ACCESS_KEY,
        config=Config(signature_version="s3v4"),
        region_name=MOTO_REGION,
    )


@pytest.fixture()
def r2(monkeypatch: pytest.MonkeyPatch) -> Iterator[S3Client]:
    """In-memory R2. Yields the moto S3 client backing ``app.services.r2_storage``.

    Buckets from :func:`bucket_names` exist and are empty. No network, no sleeps.
    """
    # Hold the real (cached) callable: after the monkeypatch below, the module attribute
    # is the fake, and monkeypatch's own teardown runs *after* this fixture's, so the
    # exit-side cache_clear must go through this reference.
    real_get_r2_client = r2_storage.get_r2_client
    real_get_r2_client.cache_clear()

    # Ambient AWS credentials must never reach moto (nor a real endpoint on a leak).
    for var in (
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SECURITY_TOKEN",
        "AWS_SESSION_TOKEN",
    ):
        monkeypatch.setenv(var, "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", MOTO_REGION)

    # Make `settings` look configured: the real get_r2_client raises RuntimeError when
    # account id / access key are missing, and callers branch on r2_public_url.
    monkeypatch.setattr(settings, "r2_account_id", FAKE_ACCOUNT_ID)
    monkeypatch.setattr(settings, "r2_access_key_id", FAKE_ACCESS_KEY_ID)
    monkeypatch.setattr(settings, "r2_secret_access_key", FAKE_SECRET_ACCESS_KEY)
    monkeypatch.setattr(settings, "r2_public_url", FAKE_PUBLIC_URL)

    mock = mock_aws()
    mock.start()
    try:
        client = _moto_client()
        for bucket in bucket_names():
            client.create_bucket(Bucket=bucket)

        @lru_cache
        def fake_get_r2_client() -> S3Client:
            """Stand-in for the real accessor — cached, so ``.cache_clear()`` works."""
            return client

        monkeypatch.setattr(r2_storage, "get_r2_client", fake_get_r2_client)
        yield client
    finally:
        mock.stop()
        # Both sides: whatever is cached now (fake client, or a real one built by code
        # under test before the patch landed) dies with this test.
        real_get_r2_client.cache_clear()
