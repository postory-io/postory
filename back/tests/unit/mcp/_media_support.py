"""Shared set-up for the media-tool tests — an MCP caller, R2 as a dict, bytes.

Split out of ``test_mcp_media.py`` when the video attach tests
(``test_mcp_media_video.py``) needed the same fixtures and the two files
together would have passed the 500-line cap. Import the fixtures by name, like
``fake_redis``: ``from tests.unit.mcp._media_support import solo, store  # noqa: F401``.
"""

from __future__ import annotations

import hashlib
import io
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.media_asset import MediaAsset
from app.models.post_media import PostMedia
from tests.factories import make_user, make_x_connection
from tests.unit.mcp._caller import as_caller

CONNECTED_AT = datetime(2026, 1, 1, tzinfo=timezone.utc)
IMAGE_URL = "https://cdn.example.com/photo.jpg"


def error(raised) -> dict:
    return json.loads(str(raised.value))


def encoded(fmt: str, size=(8, 8)) -> bytes:
    """Real encoded image bytes. Duplicated from ``test_mcp_media_fetch`` on
    purpose: six lines of PIL beats one test module importing another."""
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", size, (10, 20, 30)).save(buffer, fmt)
    return buffer.getvalue()


def make_asset(db, user, store=None, *, name="photo.png", media_type="image", size=4096, alt=None,
               age_s=0, deleted=False, **extra) -> MediaAsset:
    """One library file, its object in ``store['library']``."""
    asset_id = uuid.uuid4()
    ext = name.rsplit(".", 1)[-1]
    key = f"{user.id}/library/{asset_id}.{ext}"
    asset = MediaAsset(
        id=asset_id, user_id=user.id, r2_key=key, public_url=f"https://cdn.test.postory/{key}",
        media_type=media_type, mime_type="video/mp4" if media_type == "video" else "image/png",
        file_size=size, file_name=name, alt_text=alt,
        created_at=datetime.now(timezone.utc) - timedelta(seconds=age_s),
        deleted_at=datetime.now(timezone.utc) if deleted else None, **extra,
    )
    db.add(asset)
    db.flush()
    if store is not None:
        store["library"][key] = size
    return asset


def rows(db, post) -> list[PostMedia]:
    db.expire_all()
    return db.query(PostMedia).filter(PostMedia.post_id == post.id).all()


@pytest.fixture()
def solo(db, monkeypatch):
    user = make_user(db)
    connection = make_x_connection(
        db, user, platform_user_id="1", platform_username="me",
        created_at=CONNECTED_AT,
    )
    as_caller(monkeypatch, db, user)
    return user, connection


@pytest.fixture()
def store(monkeypatch):
    """R2 as a dict, so nothing reaches real storage whatever the stack holds.

    ``objects`` holds the posts' objects; the media library's own copies
    (``{user}/library/…``, made once an attach is final) go to ``library``, so
    a count of a post's objects stays a count of that post's.
    """
    objects: dict[str, int] = {}
    library = objects
    deleted: list[str] = []

    def upload(key, data, content_type):
        objects[key] = len(data)

    def upload_fileobj(key, fileobj, content_type):
        # Read the way boto3's transfer manager does — in parts, through
        # ``read`` — so a wrapper's own ``read`` (the upload deadline) runs.
        size = 0
        while chunk := fileobj.read(1024 * 1024):
            size += len(chunk)
        objects[key] = size

    # Each object's content digest (``object_sha256``): its own key's when written, its
    # source's when copied, so a copy has its source's bytes and no two writes match.
    digests: dict[str, str] = {}

    def copy(source, dest, *, at_most=None):
        size = objects.get(source, library.get(source, 0))
        (library if "/library/" in dest else objects)[dest] = size
        digests[dest] = digests.get(source) or hashlib.sha256(source.encode()).hexdigest()

    def sha256_of(key):
        if key not in objects and key not in library:
            from botocore.exceptions import ClientError

            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        return digests.get(key) or hashlib.sha256(key.encode()).hexdigest()

    def delete(key):
        deleted.append(key)
        objects.pop(key, None)
        library.pop(key, None)

    # A stored file's address is the bucket's public one; the stack's .env may have none.
    monkeypatch.setattr("app.config.settings.r2_public_url", "https://cdn.test.postory")
    monkeypatch.setattr("app.services.r2_storage.upload_bytes", upload)
    monkeypatch.setattr("app.services.r2_storage.upload_fileobj", upload_fileobj)
    monkeypatch.setattr("app.services.r2_storage.copy_object", copy)
    monkeypatch.setattr("app.services.r2_storage.object_sha256", sha256_of)
    def delete_many(keys):
        for key in keys:
            objects.pop(key, None)
        return []

    monkeypatch.setattr("app.services.r2_storage.delete_objects", delete_many)
    monkeypatch.setattr("app.services.r2_storage.delete_object", delete)
    # ``media.py`` binds these at import, so the patch goes on ITS namespace.
    monkeypatch.setattr("app.services.media.delete_object", delete)
    monkeypatch.setattr(
        "app.services.media.head_object",
        lambda key: ({"ContentLength": objects[key]} if key in objects else None),
    )
    # The library reads an attachment's ETag before it copies (duplicates);
    # this store keeps sizes only, so no ETag and never a duplicate.
    monkeypatch.setattr(
        "app.services.r2_storage.head_object",
        lambda key, bucket=None: ({"ContentLength": objects[key]} if key in objects else None),
    )
    # ``request_upload`` still mints a presigned URL this path throws away.
    monkeypatch.setattr(
        "app.services.media.generate_presigned_upload_url",
        lambda key, content_type: "https://presign.invalid/put",
    )
    return {"objects": objects, "library": library, "deleted": deleted}
