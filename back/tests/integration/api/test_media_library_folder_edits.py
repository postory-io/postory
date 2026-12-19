"""Folder rename and delete, image size, the duplicate answered at
presign, and one file for a photo sent in the chat and uploaded to the library.

Real routes, real DB, the moto R2 fake (its ETag is the bytes' MD5, as R2's is
for a single-part upload).
"""

from __future__ import annotations

import hashlib
import io

import pytest
from PIL import Image

from app.config import settings
from app.models.chat_attachment import ChatAttachment
from app.models.media_asset import MediaAsset
from app.models.media_folder import MediaFolder
from tests.factories import auth_headers
from tests.factories.adk_sessions import fake_adk, make_session_post  # noqa: F401
from tests.integration.api.test_chat_attachments import jpeg_with_gps, upload
from tests.integration.api.test_chat_photo_attach import _attach, _chat
from tests.integration.api.test_media_library_filling import _direct, _exists
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.support.images import image_bytes

pytestmark = pytest.mark.integration
LIBRARY = "/api/media-library"
FOLDERS = f"{LIBRARY}/folders"


def _folder(client, headers, name, parent_id=None) -> str:
    made = client.post(FOLDERS, headers=headers, json={"name": name, "parent_id": parent_id})
    assert made.status_code == 201, made.text
    return made.json()["id"]


def _file(client, r2, db, headers, body: bytes, folder_id=None) -> str:
    asset_id = _direct(client, r2, db, headers, body, folder_id=folder_id)
    assert client.post(f"{LIBRARY}/{asset_id}/confirm", headers=headers).status_code == 200
    return asset_id


def _png(size=(30, 20)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (10, 200, 10)).save(out, format="PNG")
    return out.getvalue()


def _md5(body: bytes) -> str:
    return hashlib.md5(body).hexdigest()


# ─── rename ─────────────────────────────────────────────────────────────────


def test_rename_keeps_the_sibling_rule_and_the_owner(client, db, as_user, second_user):
    campaign = _folder(client, as_user, "Campaign")
    _folder(client, as_user, "Drafts")
    nested = _folder(client, as_user, "Final", campaign)

    renamed = client.patch(f"{FOLDERS}/{campaign}", headers=as_user, json={"name": "  Launch  "})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json() == {"id": campaign, "parent_id": None, "name": "Launch"}
    clash = client.patch(f"{FOLDERS}/{campaign}", headers=as_user, json={"name": "DRAFTS"})
    assert clash.status_code == 409 and clash.json()["code"] == "media_folder_exists"
    assert db.get(MediaFolder, campaign).name == "Launch"
    # Its own name in another case is no clash; a name used at another level is free.
    assert client.patch(f"{FOLDERS}/{campaign}", headers=as_user, json={"name": "LAUNCH"}).status_code == 200
    assert client.patch(f"{FOLDERS}/{nested}", headers=as_user, json={"name": "Drafts"}).status_code == 200
    assert client.patch(f"{FOLDERS}/{campaign}", headers=as_user, json={"name": "   "}).status_code == 422

    foreign = client.patch(f"{FOLDERS}/{campaign}", headers=auth_headers(second_user), json={"name": "Mine"})
    assert foreign.status_code == 404 and foreign.json()["code"] == "media_folder_not_found"
    assert db.get(MediaFolder, campaign).name == "LAUNCH"


# ─── delete ─────────────────────────────────────────────────────────────────


def test_delete_takes_the_tree_and_keeps_every_file_in_the_root(client, db, as_user, second_user, r2):
    peer = auth_headers(second_user)
    campaign = _folder(client, as_user, "Campaign")
    final = _folder(client, as_user, "Final", campaign)
    deeper = _folder(client, as_user, "Deeper", final)
    other = _folder(client, as_user, "Other")
    in_campaign = _file(client, r2, db, as_user, image_bytes("in campaign"), campaign)
    in_deeper = _file(client, r2, db, as_user, image_bytes("in deeper"), deeper)
    in_other = _file(client, r2, db, as_user, image_bytes("in other"), other)
    root_a = _file(client, r2, db, as_user, image_bytes("root a"))
    root_b = _file(client, r2, db, as_user, image_bytes("root b"))
    # The root has a manual order; the files that land there are unranked, so they show first.
    placed = client.post(f"{LIBRARY}/reorder", headers=as_user,
                         json={"asset_ids": [root_b], "folder_id": None, "anchor_id": root_a, "placement": "after"})
    assert placed.status_code == 204, placed.text
    usage = client.get(LIBRARY, headers=as_user).json()["usage"]
    keys = {asset_id: db.get(MediaAsset, asset_id).r2_key for asset_id in (in_campaign, in_deeper)}

    assert client.delete(f"{FOLDERS}/{campaign}", headers=peer).status_code == 404
    gone = client.delete(f"{FOLDERS}/{campaign}", headers=as_user)

    assert gone.status_code == 204, gone.text
    assert {f["id"] for f in client.get(FOLDERS, headers=as_user).json()} == {other}
    db.expire_all()
    for folder_id in (campaign, final, deeper):
        assert db.get(MediaFolder, folder_id) is None
    root = client.get(LIBRARY, headers=as_user, params={"folder": "root"}).json()
    ids = [row["id"] for row in root["items"]]
    assert set(ids) == {in_campaign, in_deeper, root_a, root_b}
    assert set(ids[:2]) == {in_campaign, in_deeper} and ids[2:] == [root_a, root_b]
    for asset_id in (in_campaign, in_deeper):
        asset = db.get(MediaAsset, asset_id)
        assert (asset.folder_id, asset.sort_rank, asset.deleted_at) == (None, None, None)
        assert _exists(r2, keys[asset_id])
    assert str(db.get(MediaAsset, in_other).folder_id) == other
    assert root["usage"] == usage  # no file deleted, the room unchanged
    assert client.delete(f"{FOLDERS}/{campaign}", headers=as_user).status_code == 404


# ─── width and height ───────────────────────────────────────────────────────


def test_a_direct_upload_and_a_chat_photo_save_record_the_image_size(client, db, as_user, r2):
    asset_id = _file(client, r2, db, as_user, _png((30, 20)))
    item = next(row for row in client.get(LIBRARY, headers=as_user).json()["items"] if row["id"] == asset_id)
    assert (item["width"], item["height"]) == (30, 20)
    # A quarter-turned phone photo reports the size it shows.
    turned = _file(client, r2, db, as_user, jpeg_with_gps((64, 48)))
    assert (db.get(MediaAsset, turned).width, db.get(MediaAsset, turned).height) == (48, 64)


# ─── the duplicate at presign ───────────────────────────────────────────────


def test_a_known_hash_answers_the_presign_and_sends_nothing(client, db, user, as_user, r2):
    body = _png((12, 12))
    kept = _file(client, r2, db, as_user, body)
    pending_before = db.query(MediaAsset).filter(MediaAsset.user_id == user.id).count()

    started = client.post(f"{LIBRARY}/upload", headers=as_user, json={
        "file_name": "again.png", "mime_type": "image/png", "file_size": len(body), "content_md5": _md5(body).upper(),
    })

    assert started.status_code == 200, started.text
    answer = started.json()
    assert answer["duplicate"] is True and answer["upload_url"] is None
    assert answer["asset_id"] == kept and answer["asset"]["id"] == kept and answer["asset"]["duplicate"] is True
    assert db.query(MediaAsset).filter(MediaAsset.user_id == user.id).count() == pending_before
    # The browser downsized the file it was given: the picked file's hash finds it too.
    downsized = client.post(f"{LIBRARY}/upload", headers=as_user, json={
        "file_name": "big.png", "mime_type": "image/png", "file_size": 999, "content_md5": "0" * 32,
        "original_md5": _md5(body), "original_size": len(body),
    }).json()
    assert downsized["duplicate"] is True and downsized["asset_id"] == kept
    # An unknown hash starts an upload as before; a malformed one is refused.
    fresh = client.post(f"{LIBRARY}/upload", headers=as_user, json={
        "file_name": "new.png", "mime_type": "image/png", "file_size": 5, "content_md5": _md5(b"fresh"),
    }).json()
    assert fresh["duplicate"] is False and fresh["upload_url"]
    assert client.post(f"{LIBRARY}/upload", headers=as_user, json={
        "file_name": "x.png", "mime_type": "image/png", "file_size": 5, "content_md5": "zz",
    }).status_code == 422


# ─── a chat photo and the same file in the library ──────────────────────────


def test_a_chat_photo_saved_then_the_same_file_uploaded_is_one_file(client, db, user, as_user, r2):
    original = jpeg_with_gps()
    photo_id, _ = upload(client, db, r2, as_user, original)
    assert client.post(f"/api/chat-attachments/{photo_id}/confirm", headers=as_user).status_code == 200
    photo = db.get(ChatAttachment, photo_id)
    assert (photo.original_etag, photo.original_size) == (_md5(original), len(original))
    assert photo.file_size != len(original)  # the chat holds a re-encode
    saved = client.post(f"/api/chat-attachments/{photo_id}/save-to-library", headers=as_user).json()

    presign = client.post(f"{LIBRARY}/upload", headers=as_user, json={
        "file_name": "IMG_1.jpg", "mime_type": "image/jpeg", "file_size": len(original), "content_md5": _md5(original),
    }).json()
    assert presign["duplicate"] is True and presign["asset_id"] == saved["id"]
    # A client that sends no hash: the confirm folds it into the same file.
    late = _direct(client, r2, db, as_user, original)
    folded = client.post(f"{LIBRARY}/{late}/confirm", headers=as_user).json()
    assert folded["duplicate"] is True and folded["id"] == saved["id"]
    assert client.get(LIBRARY, headers=as_user).json()["total"] == 1


def test_a_library_file_then_the_same_photo_in_the_chat_is_one_file(client, db, user, as_user, r2):
    original = jpeg_with_gps((40, 30))
    kept = _file(client, r2, db, as_user, original)
    photo_id, _ = upload(client, db, r2, as_user, original)
    assert client.post(f"/api/chat-attachments/{photo_id}/confirm", headers=as_user).status_code == 200

    saved = client.post(f"/api/chat-attachments/{photo_id}/save-to-library", headers=as_user).json()

    assert saved["duplicate"] is True and saved["id"] == kept
    assert client.get(LIBRARY, headers=as_user).json()["total"] == 1


def test_a_chat_photo_added_to_a_post_is_known_by_the_file_sent(client, db, user, as_user, r2, fake_adk, fake_redis):
    sid, (photo_id,) = _chat(db, user, fake_adk, [make_session_post(id="p1")])
    sent = b"the original phone file"
    photo = db.get(ChatAttachment, photo_id)
    photo.original_etag, photo.original_size = _md5(sent), len(sent)
    db.commit()

    assert _attach(client, as_user, photo_id, sid, "p1").status_code == 200

    asset = db.query(MediaAsset).filter(MediaAsset.user_id == user.id).one()
    assert (asset.original_etag, asset.original_size) == (_md5(sent), len(sent))
    again = client.post(f"{LIBRARY}/upload", headers=as_user, json={
        "file_name": "phone.jpg", "mime_type": "image/jpeg", "file_size": len(sent), "content_md5": _md5(sent),
    }).json()
    assert again["duplicate"] is True and again["asset_id"] == str(asset.id)
