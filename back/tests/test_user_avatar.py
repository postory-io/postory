"""The user's own photo (``services/user_avatar``, ``/api/profile/avatar``): Settings → General."""

from __future__ import annotations

import base64
import io

import pytest
from PIL import Image

import app.services.auth as auth_svc
from app.config import settings
from app.database import SessionLocal
from app.models.user import User
from app.services import user_avatar
from tests.factories import auth_headers, make_user
from tests.support.fakes.r2 import r2  # noqa: F401 — fixture

GOOGLE = "https://lh3.googleusercontent.com/a"


def _photo(size=(900, 600), fmt="JPEG", orientation=None, paint=None) -> bytes:
    img = Image.new("RGB", size, "white")
    if paint:
        img.paste(paint[0], paint[1])
    exif = Image.Exif()
    if orientation:
        exif[0x0112] = orientation
    exif[0x010F] = "PhoneMaker"
    out = io.BytesIO()
    img.save(out, format=fmt, exif=exif)
    return out.getvalue()


def _put(client, user, data: bytes):
    return client.put(
        "/api/profile/avatar", json={"image": base64.b64encode(data).decode()}, headers=auth_headers(user),
    )


def _keys(r2, user) -> list[str]:
    found = r2.list_objects_v2(Bucket=settings.r2_bucket_name, Prefix=f"{user.id}/")
    return [row["Key"] for row in found.get("Contents", [])]


def _stored(r2, user) -> Image.Image:
    [key] = _keys(r2, user)
    return Image.open(io.BytesIO(r2.get_object(Bucket=settings.r2_bucket_name, Key=key)["Body"].read()))


def test_a_photo_is_saved_square_and_without_its_metadata(raw_client, db, r2):
    user = make_user(db, avatar_url=GOOGLE)
    db.commit()
    # Upright it is 600x900 with red on top: stored sideways, as a phone does (orientation 6).
    answer = _put(raw_client, user, _photo(orientation=6, paint=("red", (0, 0, 300, 600))))
    assert answer.status_code == 200, answer.text
    assert answer.json()["avatar_uploaded"] is True
    with SessionLocal() as fresh:
        assert fresh.get(User, user.id).avatar_url == answer.json()["avatar_url"]
    stored = _stored(r2, user)
    assert (stored.format, stored.size) == ("WEBP", (512, 512))
    assert not stored.getexif()
    red, white = stored.convert("RGB").getpixel((256, 10)), stored.convert("RGB").getpixel((256, 500))
    assert red[0] > 200 and red[1] < 60 and min(white) > 200


def test_a_new_photo_replaces_the_old_file_and_removing_leaves_none(client, db, r2):
    user = make_user(db)
    first = _put(client, user, _photo()).json()["avatar_url"]
    second = _put(client, user, _photo(fmt="PNG")).json()["avatar_url"]
    assert first != second and len(_keys(r2, user)) == 1 and second.endswith(_keys(r2, user)[0])
    gone = client.delete("/api/profile/avatar", headers=auth_headers(user))
    assert gone.status_code == 200
    assert (gone.json()["avatar_url"], gone.json()["avatar_uploaded"]) == (None, False)
    assert _keys(r2, user) == []


def test_a_providers_picture_is_not_removed(client, db, r2):
    user = make_user(db, avatar_url=GOOGLE)
    answer = client.delete("/api/profile/avatar", headers=auth_headers(user))
    assert (answer.json()["avatar_url"], answer.json()["avatar_uploaded"]) == (GOOGLE, False)


def test_another_accounts_photo_is_not_ones_own(db, r2):
    owner, other = make_user(db), make_user(db)
    user_avatar.set_avatar(db, owner, _photo())
    other.avatar_url = owner.avatar_url
    assert user_avatar.own_avatar_key(other) is None


@pytest.mark.parametrize("data", [b"not an image", _photo()[:200], _photo((40, 30), fmt="TIFF")], ids=["text", "cut_short", "tiff"])
def test_what_is_no_photo_is_refused(client, db, r2, data):
    user = make_user(db, avatar_url=GOOGLE)
    answer = _put(client, user, data)
    assert (answer.status_code, answer.json()["code"]) == (422, "unreadable_image")
    db.refresh(user)
    assert user.avatar_url == GOOGLE and _keys(r2, user) == []


def test_too_big_a_file_and_too_many_pixels_are_refused(client, db, r2, monkeypatch):
    user = make_user(db)
    assert _put(client, user, b"x" * 1_500_001).status_code == 422
    monkeypatch.setattr(user_avatar, "MAX_PIXELS", 100)
    assert _put(client, user, _photo()).json()["code"] == "unreadable_image"
    assert _keys(r2, user) == []


def test_a_photo_that_was_not_stored_changes_nothing(client, db, r2, monkeypatch):
    user = make_user(db, avatar_url=GOOGLE)

    def down(*_a, **_k):
        raise RuntimeError("storage is down")

    monkeypatch.setattr(user_avatar.r2_storage, "upload_bytes", down)
    assert _put(client, user, _photo()).status_code == 500
    db.refresh(user)
    assert user.avatar_url == GOOGLE


def test_an_account_with_no_plan_may_set_one(client, db, r2, monkeypatch):
    monkeypatch.setattr(settings, "plan_enforcement_enabled", True)
    user = make_user(db, plan="free", plan_source="system", payg_access=False)
    assert _put(client, user, _photo()).status_code == 200


@pytest.mark.parametrize("uploaded", [True, False])
def test_a_google_sign_in_keeps_an_uploaded_photo(client, db, r2, monkeypatch, uploaded):
    user = make_user(db, avatar_url=GOOGLE, google_id="google-sub-avatar")
    if uploaded:
        user_avatar.set_avatar(db, user, _photo())
    before = user.avatar_url
    monkeypatch.setattr(auth_svc, "GOOGLE_OAUTH_CLIENT_ID", "client")
    monkeypatch.setattr(auth_svc.id_token, "verify_oauth2_token", lambda *a, **k: {
        "sub": "google-sub-avatar", "email": user.email, "email_verified": True, "picture": f"{GOOGLE}/new",
    })
    assert client.post("/api/auth/google", json={"token": "id.jwt.token"}).status_code == 200
    db.refresh(user)
    assert user.avatar_url == (before if uploaded else f"{GOOGLE}/new")
