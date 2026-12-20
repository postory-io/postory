"""Multipart protocol over real routes and PostgreSQL with the test S3 bucket."""
import hashlib
from datetime import datetime, timedelta, timezone

import pytest

from app.config import settings
from app.models.media_asset import MediaAsset
from app.services import media_library_uploads, r2_storage
from tests.support.fakes.r2 import r2  # noqa: F401
from tests.unit.services.test_video_container import already_faststart, box


def test_resume_and_complete_read_storage_parts_once(client, db, as_user, r2):
    film = already_faststart()
    film += box(b"free", bytes(r2_storage.MULTIPART_CHUNK_BYTES + 4 - len(film) - 8))
    chunk, tail = film[:-4], film[-4:]
    body = {"file_name": "clip.mp4", "mime_type": "video/mp4", "file_size": len(chunk) + len(tail),
            "resumable": True, "content_md5": hashlib.md5(chunk + tail, usedforsecurity=False).hexdigest()}
    def start():
        response = client.post("/api/media-library/upload", headers=as_user, json=body)
        assert response.status_code == 200, response.text
        return response.json()
    first = start()
    assert first["multipart"]
    asset = db.get(MediaAsset, first["asset_id"])
    bucket = {"Bucket": settings.r2_bucket_name, "Key": asset.r2_key, "UploadId": asset.multipart_id}
    base = f"/api/media-library/{asset.id}"
    parts = client.get(f"{base}/parts", headers=as_user).json()
    assert parts["received"] == [] and set(parts["upload_urls"]) == {"1", "2"}
    r2.upload_part(**bucket, PartNumber=1, Body=chunk)
    assert start()["asset_id"] == first["asset_id"]
    partial = client.get(f"{base}/parts", headers=as_user).json()
    assert partial["received"] == [1] and set(partial["upload_urls"]) == {"2"}
    assert client.post(f"{base}/confirm", headers=as_user).status_code == 409
    r2.upload_part(**bucket, PartNumber=2, Body=tail)
    confirmed = client.post(f"{base}/confirm", headers=as_user)
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["file_size"] == body["file_size"]
    assert client.post(f"{base}/confirm", headers=as_user).json()["id"] == first["asset_id"]
    assert client.get("/api/media-library", headers=as_user).json()["usage"]["bytes"] == body["file_size"]


def test_shorter_retention_lists_only_eligible_history_and_keeps_draft_and_pin(client, db, user, as_user, r2):
    from app.services.media_retention import sweep_gallery
    from tests.factories import make_post, make_post_media
    from tests.integration.api.test_chat_attachments_library import library_file

    now = datetime.now(timezone.utc)
    published = make_post(db, user, status="published")
    draft = make_post(db, user, status="draft")
    stale, protected, pinned = [library_file(db, r2, user, data) for data in (b"released", b"draft", b"saved")]
    for asset in (stale, protected, pinned):
        asset.keep_in_library = asset.id == pinned.id
        asset.last_used_at = now - timedelta(days=12)
    for asset, post in ((stale, published), (protected, published), (protected, draft)):
        make_post_media(db, post, asset_id=asset.id, r2_key=asset.r2_key, file_size=asset.file_size)
    db.commit()
    assert sweep_gallery(db, now) == 0
    assert client.put("/api/media-library/retention", headers=as_user, json={"published": 0, "drafts": 0}).status_code == 200
    assert sweep_gallery(db, now + timedelta(days=365)) == 0
    preview = client.get("/api/media-library/retention/preview?kind=published&days=7", headers=as_user)
    assert preview.status_code == 200, preview.text
    assert preview.json()["bytes"] == len(b"released")
    assert [p["id"] for p in preview.json()["posts"]] == [str(published.id)]
    assert client.put("/api/media-library/retention", headers=as_user, json={"published": 7}).status_code == 200
    assert sweep_gallery(db, now) == 1
    db.expire_all()
    assert stale.deleted_at and published.status == "published" and not pinned.deleted_at and not protected.deleted_at


def test_composer_attaches_uploaded_gallery_bytes_per_request_without_confirm(client, db, user, as_user, r2):
    """The same file uploaded to part 1 and to part 2: each request is its own
    attachment of the one library file, no PUT or confirm, no more room; the
    save keeps the photo on both parts."""
    from app.models.post_media import PostMedia
    from app.services.media_library import library_usage
    from tests.factories import make_post
    from tests.integration.api.test_chat_attachments_library import library_file

    data = b"already here"
    asset = library_file(db, r2, user, data)
    asset.content_etag = hashlib.md5(data, usedforsecurity=False).hexdigest()
    post = make_post(db, user)
    db.commit()
    room = library_usage(db, user)
    body = {"file_name": "same.jpg", "file_size": len(data), "mime_type": "image/jpeg", "content_md5": asset.content_etag}
    def add():
        response = client.post(f"/api/posts/{post.id}/media/upload", headers=as_user, json=body)
        assert response.status_code == 200, response.text
        return response.json()
    first, second = add(), add()
    assert first["upload_url"] is None and first["attached"]["status"] == "uploaded"
    assert second["upload_url"] is None and second["attached"]["id"] != first["attached"]["id"]
    assert library_usage(db, user) == room
    saved = client.put(f"/api/posts/{post.id}", headers=as_user, json={"parts": [
        {"content": "one", "media_ids": [first["media_id"]]},
        {"content": "two", "media_ids": [second["media_id"]]},
    ]})
    assert saved.status_code == 200, saved.text
    db.expire_all()
    rows = db.query(PostMedia).filter_by(post_id=post.id).all()
    assert len(rows) == 2 and {row.asset_id for row in rows} == {asset.id}
    assert sorted(row.segment_id is None for row in rows) == [False, True]


def test_save_gives_an_id_listed_on_two_parts_its_own_row(client, db, user, as_user, r2):
    """A caller listing one attachment on two parts keeps it on both: the later
    part gets its own row of the library file, and a repeat save reuses it."""
    from app.models.post_media import PostMedia
    from tests.factories import make_post
    from tests.integration.api.test_chat_attachments_library import library_file

    asset = library_file(db, r2, user, b"shared bytes")
    post = make_post(db, user)
    db.commit()
    attached = client.post(f"/api/posts/{post.id}/media/from-library", headers=as_user,
                           json={"asset_id": str(asset.id)})
    assert attached.status_code in (200, 201), attached.text
    media_id = attached.json()["id"]
    parts = {"parts": [{"content": "one", "media_ids": [media_id]}, {"content": "two", "media_ids": [media_id]}]}
    for _ in range(2):
        saved = client.put(f"/api/posts/{post.id}", headers=as_user, json=parts)
        assert saved.status_code == 200, saved.text
        db.expire_all()
        rows = db.query(PostMedia).filter_by(post_id=post.id).all()
        assert len(rows) == 2 and {row.asset_id for row in rows} == {asset.id}
        by_part = {row.segment_id is None: row for row in rows}
        assert str(by_part[True].id) == media_id and by_part[False].segment_id is not None
        parts["parts"][1]["id"] = str(by_part[False].segment_id)


def test_impact_hides_studio_shadow_and_preserves_all_underlying_references(client, db, user, as_user, r2):
    from app.models.post_media import PostMedia
    from app.services.media_retention import sweep_gallery
    from tests.factories import make_post, make_post_media
    from tests.integration.api.test_chat_attachments_library import library_file

    asset = library_file(db, r2, user, b"shared")
    asset.keep_in_library = False
    asset.last_used_at = datetime.now(timezone.utc) - timedelta(days=60)
    shadow, saved = [make_post(db, user, status=status, content="Studio title") for status in ("session_shadow", "draft")]
    published = make_post(db, user, status="published", content="Published history")
    scheduled = make_post(db, user, status="scheduled", content="Later")
    for post in (shadow, saved, published, scheduled):
        make_post_media(db, post, asset_id=asset.id, r2_key=asset.r2_key)
    db.commit()
    args = {"asset_ids": [str(asset.id)]}
    preview = client.post("/api/media-library/delete/preview", headers=as_user, json=args)
    assert preview.status_code == 200
    assert {item["id"] for item in preview.json()["posts"]} == {str(post.id) for post in (saved, published, scheduled)}
    assert sweep_gallery(db, datetime.now(timezone.utc)) == 0
    removed = client.post("/api/media-library/delete", headers=as_user, json={**args, "force": True})
    assert removed.status_code == 200 and removed.json()["deleted"] == [str(asset.id)]
    db.expire_all()
    for post in (shadow, saved, published, scheduled):
        assert db.query(PostMedia).filter_by(post_id=post.id).one().status == "removed"
    assert published.status == "published"


@pytest.mark.parametrize("abort_outage", [False, True], ids=["inline", "retry-after-outage"])
def test_account_erasure_removes_incomplete_uploads(client, db, as_user, user, second_user, r2, monkeypatch, abort_outage):
    from app.models.user import User
    from app.services import user_deletion
    from app.tasks.user_purge import retry_user_media_purge

    bucket = settings.r2_bucket_name
    owner_id = user.id
    response = client.post("/api/media-library/upload", headers=as_user, json={
        "file_name": "unfinished.mp4", "mime_type": "video/mp4", "file_size": 32 * 1024**2,
        "resumable": True,
    })
    assert response.status_code == 200
    asset = db.get(MediaAsset, response.json()["asset_id"])
    r2.upload_part(Bucket=bucket, Key=asset.r2_key, UploadId=asset.multipart_id, PartNumber=1, Body=b"held bytes")
    other_key = f"{second_user.id}/library/unfinished.mp4"
    other_id = r2_storage.start_multipart(other_key, "video/mp4")
    r2.upload_part(Bucket=bucket, Key=other_key, UploadId=other_id, PartNumber=1, Body=b"another user")

    jobs = []
    monkeypatch.setattr(retry_user_media_purge, "delay", jobs.append)
    if abort_outage:
        def unavailable(*args):
            raise OSError("simulated R2 outage")

        monkeypatch.setattr(user_deletion, "abort_multipart", unavailable)
        # Recovery must discover uploads from storage even if no reservation survived.
        r2_storage.start_multipart(f"{owner_id}/library/untracked.mp4", "video/mp4")
    user_deletion.purge_user_data(db, user)
    assert db.get(User, owner_id) is None
    assert jobs == [str(owner_id)]  # the prefix purge runs on every erasure
    if abort_outage:
        assert len(r2_storage.list_multipart_uploads(f"{owner_id}/")) == 2
        assert retry_user_media_purge.run(jobs[0]) == 2
    assert r2_storage.list_multipart_uploads(f"{owner_id}/") == []
    assert retry_user_media_purge.run(str(owner_id)) == 0
    assert retry_user_media_purge.run(str(second_user.id)) == 0
    assert r2_storage.multipart_parts(other_key, other_id)[1]["Size"] == len(b"another user")


@pytest.mark.parametrize("endpoint", [None, "https://account.r2.cloudflarestorage.com"])
def test_owner_multipart_inventory_uses_both_s3_pagination_markers(r2, monkeypatch, endpoint):
    from botocore.stub import Stubber

    bucket = settings.r2_bucket_name
    monkeypatch.setattr(settings, "r2_endpoint_url", endpoint)
    prefix = "owner/library/"
    key = prefix + "same-name.mp4"
    with Stubber(r2) as storage:
        storage.add_response("list_multipart_uploads", {
            "IsTruncated": True, "NextKeyMarker": key, "NextUploadIdMarker": "first",
            "Uploads": [{"Key": key, "UploadId": "first"}],
        }, {"Bucket": bucket, "Prefix": prefix})
        storage.add_response("list_multipart_uploads", {
            "IsTruncated": False, "Uploads": [{"Key": key, "UploadId": "second"}],
        }, {"Bucket": bucket, "Prefix": prefix, "KeyMarker": key, "UploadIdMarker": "first"})
        assert r2_storage.list_multipart_uploads(prefix) == [(key, "first"), (key, "second")]
        storage.assert_no_pending_responses()
