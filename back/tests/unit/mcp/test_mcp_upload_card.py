"""The upload card's API: ``upload_card_ops`` and ``/api/mcp/uploads``.

The card holds an upload token, never the OAuth bearer, so every use re-checks
what a tool call would: the token is live, the grant is still connected and
unpaused with the drafts scope, the post is still a draft with nothing in
flight. The bytes then take the one attach (``media_ops.attach_one``) with a
"fetch" that reads the received file (``card_fetch``) — same sniff, platform
rule, caps, dedupe and R2 path as every other media write. R2 is a dict.
"""

from __future__ import annotations

import io
import json
from datetime import datetime, timezone
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.mcp import auth as auth_mod
from app.mcp import upload_card_ops as ops
from app.mcp import upload_tokens
from app.mcp.errors import Denied, McpFailure, error_body
from app.mcp.ratelimit import RateClass
from app.models.mcp_oauth import McpAuditEvent, McpCallLog, McpOAuthGrant
from tests.factories import make_post, make_publish_task, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import (  # noqa: F401  (fixture imports)
    encoded,
    rows,
    solo,
    store,
)

pytestmark = pytest.mark.db


def _movie(size: int) -> bytes:
    head = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"
    return head + b"\x00" * (size - len(head))


@pytest.fixture()
def card(db, fake_redis, solo, store, monkeypatch):
    """A draft, its owner's live grant, and a token minted for its part 1."""
    user, connection = solo
    post = make_post(db, user, social_connection_id=connection.id)
    grant_id = as_caller(monkeypatch, db, user)
    client_id = auth_mod.get_access_token().client_id
    token = upload_tokens.mint(user_id=user.id, grant_id=grant_id, client_id=client_id,
                               post_id=post.id, part=1)
    return {"user": user, "post": post, "grant_id": grant_id, "token": token}


def _upload(token: str, data: bytes, name: str = "photo.png") -> dict:
    access = ops.authorize(token, RateClass.MEDIA)
    return ops.upload(access, io.BytesIO(data), name)


def test_a_card_upload_lands_on_the_tokens_part(db, card, store):
    body = _upload(card["token"], encoded("PNG"))

    media = body["media"]
    assert media["type"] == "image" and media["mime_type"] == "image/png"
    assert media["file_name"] == "photo.png"
    assert [m["id"] for m in body["state"]["media"]] == [media["id"]]
    assert body["state"]["remaining"] == 19 and body["state"]["editable"] is True
    [row] = rows(db, card["post"])
    assert row.status == "uploaded" and store["objects"] == {row.r2_key: row.file_size}
    # The trail: who, what size, the bytes' hash — never the token.
    db.expire_all()
    event = db.query(McpAuditEvent).filter(McpAuditEvent.tool == ops.AUDIT_TOOL).one()
    assert event.status == "ok" and event.target_post_id == card["post"].id
    assert event.args_summary["content_sha"]
    logged = db.query(McpCallLog).filter(McpCallLog.tool == ops.AUDIT_TOOL).one()
    trail = json.dumps(event.args_summary) + json.dumps(logged.args) + (logged.response_text or "")
    assert card["token"] not in trail


def test_a_card_video_is_spooled_and_attached(db, card, monkeypatch):
    def buffered(*args, **kwargs):
        raise AssertionError("a video went through an in-memory path")

    monkeypatch.setattr("app.services.r2_storage.upload_bytes", buffered)
    movie = _movie(2 * 1024 * 1024)

    body = _upload(card["token"], movie, "clip.mp4")

    assert (body["media"]["type"], body["media"]["mime_type"]) == ("video", "video/mp4")
    assert body["state"]["remaining"] == 0


def test_heic_and_empty_files_are_refused_with_our_words(card):
    from app.mcp.media_chat_ops import CONVERT_HINT

    heic = b"\x00\x00\x00\x18ftypheic" + b"\x00" * 64
    with pytest.raises(McpFailure) as raised:
        _upload(card["token"], heic, "IMG_0001.HEIC")
    assert raised.value.code == "not_an_image" and CONVERT_HINT in raised.value.message
    with pytest.raises(McpFailure) as raised:
        _upload(card["token"], b"", "empty.png")
    assert raised.value.code == "empty_file"


def test_the_x_rule_holds_on_the_card(db, card):
    for size in range(20):
        _upload(card["token"], encoded("PNG", size=(8 + size, 8)), f"{size}.png")
    with pytest.raises(Exception) as raised:
        _upload(card["token"], encoded("PNG", size=(40, 8)), "over.png")
    assert error_body(raised.value)["code"] != "internal_error"
    assert len(rows(db, card["post"])) == 20


def test_the_same_file_twice_is_one_attachment(db, card):
    image = encoded("PNG", size=(11, 8))
    first = _upload(card["token"], image)
    again = _upload(card["token"], image)
    assert again["media"]["duplicate"] is True and again["media"]["id"] == first["media"]["id"]
    assert len(rows(db, card["post"])) == 1


def test_remove_takes_only_this_parts_file(db, card):
    from uuid import uuid4

    landed = _upload(card["token"], encoded("PNG"))["media"]
    access = ops.authorize(card["token"], RateClass.DELETE)
    with pytest.raises(McpFailure) as raised:
        ops.remove(access, uuid4())
    assert raised.value.code == "not_found"
    body = ops.remove(access, UUID(landed["id"]))
    assert body["state"]["media"] == [] and rows(db, card["post"]) == []


# --------------------------------------------------------------------------- #
# The MEDIA budget pays only for a stored file
# --------------------------------------------------------------------------- #
def _media_spent(user) -> int:
    from app.mcp import ratelimit

    return ratelimit.peek(user.id, RateClass.MEDIA)["day"]


def test_only_a_stored_file_spends_the_media_budget(db, card):
    """HEIC, an empty file, a 21st image and a duplicate store nothing new, so
    they cost nothing; the 20 stored images cost 20 (refusals
    locked a user out of the day's 60, shared with attach_media_from_url)."""
    heic = b"\x00\x00\x00\x18ftypheic" + b"\x00" * 64
    for data, name in ((heic, "IMG.HEIC"), (b"", "empty.png")):
        with pytest.raises(McpFailure):
            _upload(card["token"], data, name)
    assert _media_spent(card["user"]) == 0
    _upload(card["token"], encoded("PNG", size=(8, 8)), "0.png")
    again = _upload(card["token"], encoded("PNG", size=(8, 8)), "again.png")
    assert again["media"]["duplicate"] is True
    assert _media_spent(card["user"]) == 1
    for size in range(1, 20):
        _upload(card["token"], encoded("PNG", size=(8 + size, 8)), f"{size}.png")
    with pytest.raises(Exception):
        _upload(card["token"], encoded("PNG", size=(40, 8)), "over.png")
    assert _media_spent(card["user"]) == 20


def test_a_spent_budget_refuses_without_charging_more(db, card, api, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "mcp_media_per_minute", 1)
    headers = {"Authorization": f"Bearer {card['token']}"}
    first = api.post("/api/mcp/uploads", headers=headers,
                     files={"file": ("a.png", encoded("PNG", size=(9, 8)), "image/png")})
    assert first.status_code == 200, first.text
    for _ in range(3):
        refused = api.post("/api/mcp/uploads", headers=headers,
                           files={"file": ("b.png", encoded("PNG", size=(10, 8)), "image/png")})
        assert refused.status_code == 429 and refused.json()["code"] == "rate_limited"
    assert _media_spent(card["user"]) == 1
    assert len(rows(db, card["post"])) == 1


def test_a_card_refusal_never_charges_through_take(card, monkeypatch):
    """The card's MEDIA path checks, then charges on success — never ``take``,
    whose charge stands even when it refuses."""
    from app.mcp import ratelimit

    def charged(*_a, **_k):
        raise AssertionError("the card charged MEDIA up front")

    monkeypatch.setattr(ratelimit, "take", charged)
    ops.authorize(card["token"], RateClass.MEDIA)


# --------------------------------------------------------------------------- #
# Every use re-checks the token, the grant and the post
# --------------------------------------------------------------------------- #
def test_an_expired_or_unknown_token_is_link_expired(card, fake_redis):
    with pytest.raises(McpFailure) as raised:
        ops.authorize("not-a-token", RateClass.MEDIA)
    assert raised.value.code == "upload_link_expired"
    for key in fake_redis.keys("mcp:upload:*"):
        fake_redis.delete(key)
    with pytest.raises(McpFailure) as raised:
        ops.authorize(card["token"], RateClass.MEDIA)
    assert raised.value.code == "upload_link_expired"


def test_a_revoked_grant_disconnects_the_card(db, card):
    db.query(McpOAuthGrant).filter(McpOAuthGrant.id == card["grant_id"]).update(
        {"revoked_at": datetime.now(timezone.utc)})
    db.flush()
    with pytest.raises(McpFailure) as raised:
        ops.authorize(card["token"], RateClass.MEDIA)
    assert raised.value.code == "app_disconnected"


def test_a_paused_app_cannot_upload(db, card):
    db.query(McpOAuthGrant).filter(McpOAuthGrant.id == card["grant_id"]).update(
        {"paused_at": datetime.now(timezone.utc)})
    db.flush()
    with pytest.raises(Denied) as raised:
        ops.authorize(card["token"], RateClass.MEDIA)
    assert raised.value.code == "app_paused"


def test_a_token_minted_for_another_user_reaches_nothing(db, card, fake_redis):
    """Bound to its user AND grant: a token whose record names a user the
    grant does not belong to is a disconnected app, not a way in."""
    other = make_user(db)
    forged = upload_tokens.mint(user_id=other.id, grant_id=card["grant_id"],
                                client_id=auth_mod.get_access_token().client_id,
                                post_id=card["post"].id, part=1)
    with pytest.raises(McpFailure) as raised:
        ops.authorize(forged, RateClass.MEDIA)
    assert raised.value.code == "app_disconnected"


def test_a_token_for_someone_elses_post_finds_nothing(db, card, monkeypatch):
    stranger = make_user(db)
    theirs = make_post(db, stranger, social_connection_id=make_x_connection(db, stranger).id)
    token = upload_tokens.mint(user_id=card["user"].id, grant_id=card["grant_id"],
                               client_id=auth_mod.get_access_token().client_id,
                               post_id=theirs.id, part=1)
    access = ops.authorize(token, RateClass.MEDIA)
    with pytest.raises(Exception) as raised:
        ops.upload(access, io.BytesIO(encoded("PNG")), "x.png")
    assert error_body(raised.value)["code"] == "not_found"
    assert rows(db, theirs) == []


def test_a_post_no_longer_a_draft_or_mid_publish_is_refused(db, card, solo):
    _user, connection = solo
    make_publish_task(db, card["user"], post_id=card["post"].id, connection=connection, status="pending")
    with pytest.raises(Exception) as raised:
        _upload(card["token"], encoded("PNG"))
    assert error_body(raised.value)["code"] == "delivery_publishing"
    card["post"].status = "scheduled"
    db.flush()
    access = ops.authorize(card["token"], RateClass.READ)
    assert ops.state(access)["editable"] is False


# --------------------------------------------------------------------------- #
# The route
# --------------------------------------------------------------------------- #
@pytest.fixture()
def api():
    from app.api.routes.mcp_uploads import router

    app = FastAPI()
    app.include_router(router, prefix="/api")
    return TestClient(app)


def test_the_route_takes_one_multipart_file(db, card, api):
    headers = {"Authorization": f"Bearer {card['token']}"}
    response = api.post("/api/mcp/uploads", headers=headers,
                        files={"file": ("photo.png", encoded("PNG"), "image/png")})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    media_id = response.json()["media"]["id"]
    state = api.get("/api/mcp/uploads", headers=headers).json()
    assert [m["id"] for m in state["media"]] == [media_id]
    assert api.delete(f"/api/mcp/uploads/{media_id}", headers=headers).status_code == 200
    assert rows(db, card["post"]) == []


def test_the_route_maps_refusals_to_statuses(card, api):
    headers = {"Authorization": f"Bearer {card['token']}"}
    no_file = api.post("/api/mcp/uploads", headers=headers, data={"other": "x"})
    assert no_file.status_code == 400 and no_file.json()["code"] == "validation_failed"
    not_image = api.post("/api/mcp/uploads", headers=headers,
                         files={"file": ("notes.txt", b"hello", "text/plain")})
    assert not_image.status_code == 400 and not_image.json()["code"] == "not_an_image"


def test_a_bad_attachment_id_is_404_only_behind_a_good_token(card, api):
    assert api.delete("/api/mcp/uploads/not-a-uuid").status_code == 401
    headers = {"Authorization": f"Bearer {card['token']}"}
    missing = api.delete("/api/mcp/uploads/not-a-uuid", headers=headers)
    assert missing.status_code == 404 and missing.json()["code"] == "not_found"
