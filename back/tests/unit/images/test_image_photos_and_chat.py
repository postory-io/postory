"""AI images with input photos, replace on a post, and the chat as destination:
the request's checks of each photo, the price with photos,
"match photo", the photos sent as image parts, replace in place, a chat photo
plus a library copy, the one hourly limit, and failures charging nothing.
``generate.call_provider`` is patched and R2 is a dict; no network, no model."""

from __future__ import annotations

import base64
import io
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.models.chat_attachment import ChatAttachment
from app.models.image_generation import ImageGeneration
from app.models.media_asset import MediaAsset
from app.models.post_media import PostMedia
from app.services.images import generate, jobs
from app.services.images.models import IMAGE_MODELS
from tests.factories import auth_headers, make_credit_purchase, make_post, make_post_media, make_user
from tests.unit.mcp._media_support import encoded, store  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

NANO = IMAGE_MODELS["google/gemini-nano-banana-3"]
GPT = IMAGE_MODELS["openai/gpt-image-2.6-flare"]


@pytest.fixture()
def photos(store, monkeypatch):
    """R2 bytes for the input photos: ``photos[key] = bytes``; ``read_range`` reads them."""
    blobs: dict[str, bytes] = {}

    def read_range(key, start, length, bucket=None):
        from botocore.exceptions import ClientError

        if key not in blobs:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        return blobs[key][start:start + length]

    monkeypatch.setattr("app.services.r2_storage.read_range", read_range)
    return blobs


@pytest.fixture()
def provider(monkeypatch):
    """``call_provider`` as a script; ``state['seen']`` keeps each call's aspect and images."""
    state = {"result": generate.ProviderImage(data=encoded("PNG", (64, 80)), cost_usd=Decimal("0.0391")),
             "seen": []}

    def fake(prompt, model, aspect, *, images=(), **kw):
        state["seen"].append({"model": model.id, "aspect": aspect, "images": list(images)})
        if isinstance(state["result"], Exception):
            raise state["result"]
        return state["result"]

    monkeypatch.setattr(generate, "call_provider", fake)
    return state


def _user(db, credits=500):
    user = make_user(db)
    make_credit_purchase(db, user, credits=credits)
    return user


def _png(size) -> bytes:
    return encoded("PNG", size)


def _chat_photo(db, user, blobs, *, size=(300, 400), status="uploaded", session_id=None, expires_in=None,
                data=None) -> ChatAttachment:
    photo_id = uuid.uuid4()
    key = f"{user.id}/chat/{photo_id}.png"
    now = datetime.now(timezone.utc)
    row = ChatAttachment(
        id=photo_id, user_id=user.id, r2_key=key, incoming_key=f"chat-incoming/{user.id}/{photo_id}",
        public_url=f"https://cdn.test.postory/{key}", mime_type="image/png", file_size=100,
        width=size[0], height=size[1], status=status, session_id=session_id,
        expires_at=now + expires_in if expires_in is not None else None,
    )
    db.add(row)
    db.commit()
    blobs[key] = data if data is not None else _png(size)
    return row


def _post_photo(db, post, blobs, *, size=(200, 100), media_type="image", **kw) -> PostMedia:
    media = make_post_media(db, post, media_type=media_type, width=size[0], height=size[1], **kw)
    db.commit()
    blobs[media.r2_key] = _png(size)
    return media


def _request(db, user, post=None, **over):
    args = dict(post_id=post.id if post is not None else None, prompt="make it dusk", model_id=NANO.id,
                aspect="1:1", idempotency_key=uuid.uuid4())
    args.update(over)
    return jobs.request_generation(db, user, **args)


def _ref(row, kind="chat_photo"):
    return {"kind": kind, "id": str(row.id)}


def _charges(db, user):
    from app.models.credit_transaction import CreditTransaction

    return db.query(CreditTransaction).filter(
        CreditTransaction.user_id == user.id, CreditTransaction.kind == "image").all()


def _code(exc) -> str:
    return exc.value.detail["code"]


# ─── the request ───────────────────────────────────────────────────────────────


def test_references_are_checked_before_anything_is_written(db, photos, provider):
    user, other = _user(db), make_user(db)
    post = make_post(db, user)
    live = _chat_photo(db, user, photos)
    cases = {
        "reference_unavailable": [
            _ref(_chat_photo(db, other, photos)),  # another user's
            _ref(_chat_photo(db, user, photos, status="removed")),
            _ref(_chat_photo(db, user, photos, status="pending")),
            _ref(_chat_photo(db, user, photos, session_id="s1", expires_in=timedelta(minutes=-1))),  # expired
            {"kind": "chat_photo", "id": str(uuid.uuid4())},
            _ref(_post_photo(db, make_post(db, other), photos), "post_media"),
            _ref(_post_photo(db, post, photos, status="removed"), "post_media"),
            _ref(live, "post_media"),  # the right id, the wrong kind
        ],
        "reference_not_image": [_ref(_post_photo(db, post, photos, media_type="video"), "post_media")],
    }
    for code, refs in cases.items():
        for ref in refs:
            with pytest.raises(HTTPException) as exc:
                _request(db, user, post, references=[ref])
            assert exc.value.status_code == 422 and _code(exc) == code, ref
    four = [_ref(_chat_photo(db, user, photos)) for _ in range(4)]
    with pytest.raises(HTTPException) as exc:
        _request(db, user, post, references=four)
    assert _code(exc) == "too_many_references"
    assert db.query(ImageGeneration).count() == 0 and provider["seen"] == []


def test_match_needs_photos_and_resolves_from_the_first(db, photos, provider):
    user = _user(db)
    post = make_post(db, user)
    with pytest.raises(HTTPException) as exc:
        _request(db, user, post, aspect="match")
    assert _code(exc) == "unknown_aspect"
    portrait = _chat_photo(db, user, photos, size=(300, 400))
    wide = _chat_photo(db, user, photos, size=(1600, 900))
    row, _ = _request(db, user, post, aspect="match", references=[_ref(portrait), _ref(wide)])
    assert row.aspect == "3:4"


def test_match_without_a_stored_size_is_read_from_the_bytes(db, photos, provider, store):
    user = _user(db)
    post = make_post(db, user)
    photo = _chat_photo(db, user, photos, size=(900, 1600))
    photo.width = photo.height = None
    db.commit()
    row, _ = _request(db, user, post, aspect="match", references=[_ref(photo)])
    assert row.aspect == "match"
    assert jobs.run_generation(db, row.id) == "succeeded"
    db.expire_all()
    assert db.get(ImageGeneration, row.id).aspect == "9:16" and provider["seen"][0]["aspect"] == "9:16"


# ─── the worker ────────────────────────────────────────────────────────────────


# ─── replace on a post ─────────────────────────────────────────────────────────


def test_replace_takes_the_old_images_place_and_the_library_keeps_it(db, photos, provider, store):
    user = _user(db)
    post = make_post(db, user)
    first = _post_photo(db, post, photos, position=0)
    old = _post_photo(db, post, photos, position=1)
    last = _post_photo(db, post, photos, position=2)
    old_key = old.r2_key
    row, _ = _request(db, user, post, aspect="match", references=[_ref(old, "post_media")],
                      replace_media_id=old.id)
    assert row.replace_media_id == old.id

    assert jobs.run_generation(db, row.id) == "succeeded"

    db.expire_all()
    row = db.get(ImageGeneration, row.id)
    on_post = db.query(PostMedia).filter(PostMedia.post_id == post.id).order_by(PostMedia.position).all()
    assert [m.id for m in on_post] == [first.id, row.media_id, last.id]
    assert [m.position for m in on_post] == [0, 1, 2]
    # The old image came off the post; its private post object is retired after commit
    # (the library keeps its own copy under {user}/library/).
    assert db.get(PostMedia, old.id) is None and old_key not in store["objects"]
    assets = db.query(MediaAsset).filter(MediaAsset.user_id == user.id, MediaAsset.deleted_at.is_(None)).all()
    assert len(assets) >= 2
    assert all(a.r2_key.startswith(f"{user.id}/library/") and a.r2_key in store["objects"] for a in assets)
    assert row.replaced_photo_key is None  # not a copy of a chat photo
    # The new image's library file is marked AI (the Media page's AI chip).
    new_media = db.get(PostMedia, row.media_id)
    assert db.get(MediaAsset, new_media.asset_id).source == "ai"
    # The generation names the gallery file it made (its model and prompt in the gallery).
    assert row.asset_id == new_media.asset_id


def test_replacing_a_copy_of_a_chat_photo_names_that_photo_on_the_row(db, photos, provider, store):
    """Edit with AI on a post image that is a copy of a chat photo: the row keeps the
    photo's key, so that photo's chat card reads "replaced on post N"."""
    from app.services.chat_attachments.attach import photo_key

    user = _user(db)
    post = make_post(db, user)
    chat_photo = uuid.uuid4()
    copy = _post_photo(db, post, photos, position=0, file_name=f"chat-photo-3-{photo_key(chat_photo)}.jpg")
    row, _ = _request(db, user, post, references=[_ref(copy, "post_media")], replace_media_id=copy.id)

    assert jobs.run_generation(db, row.id) == "succeeded"

    db.expire_all()
    assert db.get(ImageGeneration, row.id).replaced_photo_key == photo_key(chat_photo)


def test_replace_of_media_already_gone_just_adds(db, photos, provider, store):
    user = _user(db)
    post = make_post(db, user)
    keep = _post_photo(db, post, photos, position=0)
    old = _post_photo(db, post, photos, position=1)
    row, _ = _request(db, user, post, replace_media_id=old.id)
    db.delete(old)
    db.commit()
    assert jobs.run_generation(db, row.id) == "succeeded"
    db.expire_all()
    ids = [m.id for m in db.query(PostMedia).filter(PostMedia.post_id == post.id).order_by(PostMedia.position)]
    assert ids == [keep.id, db.get(ImageGeneration, row.id).media_id]


def test_replace_of_another_posts_media_is_refused(db, photos, provider):
    user = _user(db)
    post, other_post = make_post(db, user), make_post(db, user)
    elsewhere = _post_photo(db, other_post, photos)
    with pytest.raises(HTTPException) as exc:
        _request(db, user, post, replace_media_id=elsewhere.id)
    assert _code(exc) == "replace_not_on_post"


# ─── the chat as destination ──────────────────────────────────────────────────


def test_a_chat_image_is_no_upload_for_the_daily_quota(db, photos, provider, store):
    """Plan: generated images never count toward the daily upload quota; input photos do."""
    from app.services.media_quota import count_upload_bytes_in_window

    user = _user(db)
    since = datetime.now(timezone.utc) - timedelta(hours=24)
    uploaded = _chat_photo(db, user, photos)  # a real upload: file_size 100
    assert count_upload_bytes_in_window(db, user.id, since)[0] == 100
    row, _ = _request(db, user, target="chat", session_id="sess-q", references=[_ref(uploaded)])
    assert jobs.run_generation(db, row.id) == "succeeded"
    db.expire_all()
    made = db.get(ChatAttachment, db.get(ImageGeneration, row.id).chat_attachment_id)
    assert made.file_size > 0
    assert count_upload_bytes_in_window(db, user.id, since)[0] == 100


def test_a_chat_request_takes_no_post_and_needs_a_session(db, provider):
    user = _user(db)
    post = make_post(db, user)
    with pytest.raises(HTTPException) as exc:
        _request(db, user, target="chat")
    assert _code(exc) == "session_required"
    with pytest.raises(HTTPException) as exc:
        _request(db, user, post, target="chat", session_id="s")
    assert _code(exc) == "chat_takes_no_post"
    with pytest.raises(HTTPException) as exc:
        _request(db, user)  # a post target with no post
    assert _code(exc) == "post_required"


# ─── one hourly limit ─────────────────────────────────────────────────────────


def test_thirty_starts_an_hour_by_any_path(db, provider):
    user = _user(db, credits=10_000)
    post = make_post(db, user)
    hour_ago = datetime.now(timezone.utc) - timedelta(minutes=50)
    for i in range(jobs.HOURLY_LIMIT - 1):
        row, _ = _request(db, user, post) if i % 2 else _request(db, user, target="chat", session_id="s")
        row.created_at = hour_ago if i == 0 else datetime.now(timezone.utc)
        db.commit()
    _request(db, user, target="chat", session_id="s")  # the 30th
    for kwargs in ({"post": post}, {"target": "chat", "session_id": "s"}):
        with pytest.raises(HTTPException) as exc:
            _request(db, user, **kwargs)
        assert exc.value.status_code == 429
        body = exc.value.body()
        assert body["code"] == "rate_limited" and 9 * 60 <= body["retry_after"] <= 10 * 60 + 5
    # A row older than an hour no longer counts.
    db.query(ImageGeneration).filter(ImageGeneration.user_id == user.id).update(
        {"created_at": datetime.now(timezone.utc) - timedelta(hours=2)}, synchronize_session=False)
    db.commit()
    assert _request(db, user, post)[1]


def test_the_route_answers_the_service_limit_like_its_own(client, db, provider, monkeypatch):
    monkeypatch.setattr("app.tasks.images.generate_image.delay", lambda gid, **kw: None)
    monkeypatch.setattr(jobs, "HOURLY_LIMIT", 1)
    user = _user(db)
    post = make_post(db, user)
    body = {"post_id": str(post.id), "prompt": "a lime", "model": NANO.id, "aspect": "1:1"}
    first = client.post("/api/images/generate", headers=auth_headers(user),
                        json={**body, "idempotency_key": str(uuid.uuid4())})
    assert first.status_code == 202
    over = client.post("/api/images/generate", headers=auth_headers(user),
                       json={**body, "idempotency_key": str(uuid.uuid4())})
    assert over.status_code == 429
    assert over.json()["code"] == "rate_limited" and 3500 <= over.json()["retry_after"] <= 3600


# ─── the routes ────────────────────────────────────────────────────────────────


def test_routes_with_photos_and_replace(client, db, photos, provider, store, monkeypatch):
    monkeypatch.setattr("app.tasks.images.generate_image.delay", lambda gid, **kw: None)
    user = _user(db)
    post = make_post(db, user)
    headers = auth_headers(user)
    models = client.get("/api/images/models", headers=headers).json()
    nano = next(m for m in models["models"] if m["id"] == NANO.id)
    assert nano["price_credits_with_photos"] == NANO.price_credits_with_photos and nano["max_references"] == 3
    assert "3:4" in models["match_aspects"] and "3:4" in nano["match_aspects"]

    old = _post_photo(db, post, photos, size=(400, 300), position=0)
    old_id, old_ref = old.id, _ref(old, "post_media")
    photo = _chat_photo(db, user, photos)
    body = {"post_id": str(post.id), "prompt": "warmer", "model": NANO.id, "aspect": "match",
            "idempotency_key": str(uuid.uuid4()), "replace_media_id": str(old_id),
            "references": [old_ref, _ref(photo)]}
    started = client.post("/api/images/generate", headers=headers, json=body)
    assert started.status_code == 202, started.text
    got = started.json()
    assert got["aspect"] == "4:3" and got["price_credits"] == NANO.price_credits_with_photos
    # A base has no role ("example" marks a photo only followed).
    assert got["references"] == [{**r, "role": None} for r in body["references"]] and got["replace_media_id"] == str(old_id)

    jobs.run_generation(db, uuid.UUID(got["id"]))
    polled = client.get(f"/api/images/generations/{got['id']}", headers=headers).json()
    assert polled["status"] == "succeeded" and polled["media"]["position"] == 0
    assert polled["chat_photo"] is None and polled["session_id"] is None

    refused = client.post("/api/images/generate", headers=headers, json={
        **body, "idempotency_key": str(uuid.uuid4()), "references": [old_ref]})
    assert refused.status_code == 422 and refused.json()["detail"] == {"code": "reference_unavailable"}


def test_the_poll_shows_a_chat_result(client, db, provider, store):
    user = _user(db)
    row, _ = _request(db, user, target="chat", session_id="sess-9")
    jobs.run_generation(db, row.id)
    polled = client.get(f"/api/images/generations/{row.id}", headers=auth_headers(user)).json()
    db.expire_all()
    photo = db.get(ChatAttachment, db.get(ImageGeneration, row.id).chat_attachment_id)
    assert polled["session_id"] == "sess-9" and polled["chat_attachment_id"] == str(photo.id)
    assert polled["chat_photo"] == {"id": str(photo.id), "url": photo.public_url, "width": 64, "height": 80}
    assert polled["media"] is None and polled["post_id"] is None
