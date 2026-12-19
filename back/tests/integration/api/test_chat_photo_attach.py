"""``POST /api/chat-attachments/{id}/attach``: a chat photo onto a post of its chat."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.config import settings
from app.models.chat_attachment import ChatAttachment
from app.services import r2_storage
from app.services.task_redis import clear_task_keys, try_acquire_user_task
from tests.factories import auth_headers, make_post
from tests.factories.adk_sessions import fake_adk, make_session_post  # noqa: F401
from tests.support.fakes.r2 import r2  # noqa: F401
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.support.images import image_bytes

pytestmark = pytest.mark.integration


def _chat(db, user, fake_adk, posts, count=1):
    now = datetime.now(timezone.utc)
    sid = str(uuid.uuid4())
    rows, registry = [], []
    for n in range(1, count + 1):
        pid = uuid.uuid4()
        key = f"{user.id}/chat/{pid}.jpg"
        r2_storage.upload_bytes(key, image_bytes(pid.hex), "image/jpeg")
        rows.append(ChatAttachment(
            id=pid, user_id=user.id, session_id=sid, r2_key=key, incoming_key=f"chat-incoming/{user.id}/{pid}",
            public_url=f"{settings.r2_public_url}/{key}", mime_type="image/jpeg", file_size=900, width=10,
            height=10, status="uploaded", sent_at=now, expires_at=now + timedelta(days=30),
        ))
        registry.append({"n": n, "id": str(pid), "url": rows[-1].public_url, "r2_key": key})
    db.add_all(rows)
    db.commit()
    fake_adk.seed(user.id, session_id=sid, state={"posts": posts, "chat_photos": registry})
    return sid, [str(r.id) for r in rows]


def _attach(client, headers, photo_id, sid, post_id):
    return client.post(f"/api/chat-attachments/{photo_id}/attach", headers=headers,
                       json={"session_id": sid, "post_id": post_id})


def test_attach_makes_the_shadow_links_it_and_answers_the_media(client, db, user, as_user, r2, fake_adk, fake_redis):
    post = make_session_post(id="p1")
    sid, (photo,) = _chat(db, user, fake_adk, [post])

    res = _attach(client, as_user, photo, sid, "p1")

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["added"] is True and body["db_post_id"] == body["post_id"] and len(body["media"]) == 1
    board = fake_adk.raw_state(user.id, sid)["posts"][0]
    assert board["db_post_id"] == body["post_id"] and board["media_rev"] == 1
    # No alt text is made up: the internal file name is never the photo's alt; the post's
    # alt editor asks for one (and the library asset holds none either).
    from app.models.media_asset import MediaAsset
    from app.models.post_media import PostMedia

    media = db.get(PostMedia, uuid.UUID(body["media"][0]["id"]))
    assert body["media"][0].get("alt_text") is None and media.alt_text is None
    assert all(a.alt_text is None for a in db.query(MediaAsset).filter(MediaAsset.user_id == user.id))

    again = _attach(client, as_user, photo, sid, "p1").json()
    assert again["added"] is False and again["db_post_id"] is None and len(again["media"]) == 1


def test_attach_goes_onto_the_saved_draft_and_refuses_a_gone_one(client, db, user, as_user, r2, fake_adk, fake_redis):
    draft = make_post(db, user, content="saved", status="draft")
    archived = make_post(db, user, content="archived", status="archived")
    db.commit()
    posts = [make_session_post(id="p1", saved_draft_id=str(draft.id)),
             make_session_post(id="p2", saved_draft_id=str(archived.id))]
    sid, (photo,) = _chat(db, user, fake_adk, posts)

    res = _attach(client, as_user, photo, sid, "p1")
    assert res.status_code == 200 and res.json()["post_id"] == str(draft.id)
    assert res.json()["new_post_id"] is None and res.json()["closed"] is None
    gone = _attach(client, as_user, photo, sid, "p2")
    assert gone.status_code == 409 and gone.json()["code"] == "saved_draft_gone"


@pytest.mark.parametrize("on_shadow", [False, True])
def test_attach_to_a_published_post_makes_a_new_draft_copying_it(client, db, user, as_user, r2, fake_adk, fake_redis,
                                                                 on_shadow):
    """"Add to post 1" on a post that went out failed with a toast; now the
    photo goes on a new draft — post 1's text and the media its card shows (its shadow's
    once it went out, ``on_shadow``), its account — added to the board."""
    from app.models.post import Post
    from app.models.post_media import PostMedia
    from tests.factories import make_post_media

    sent = make_post(db, user, content="went out", status="published")
    shadow = make_post(db, user, content="went out", status="session_shadow")
    held = [make_post_media(db, shadow if on_shadow else sent, position=i) for i in range(20)]
    for m in held:
        r2_storage.upload_bytes(m.r2_key, b"\xff\xd8" + m.id.bytes, "image/jpeg")
    db.commit()
    sid, (photo,) = _chat(db, user, fake_adk, [make_session_post(id="p1", saved_draft_id=str(sent.id),
                                                                 db_post_id=str(shadow.id), content_platform="x")])

    res = _attach(client, as_user, photo, sid, "p1")

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["closed"] == "published" and body["added"] is True
    board = fake_adk.raw_state(user.id, sid)["posts"]
    assert [p["id"] for p in board][:1] == ["p1"] and board[1]["id"] == body["new_post_id"]
    copy = db.get(Post, uuid.UUID(board[1]["saved_draft_id"]))
    assert copy.status == "draft" and copy.content == "went out" and str(copy.id) == body["post_id"]
    # X takes 20: the copy keeps the first 19 of post 1's images and takes the photo.
    names = [m.file_name for m in db.query(PostMedia).filter(PostMedia.post_id == copy.id).order_by(PostMedia.position)]
    assert names[:19] == [m.file_name for m in held[:19]] and len(names) == 20 and names[19].startswith("chat-photo-1-")
    # Post 1 itself is untouched.
    assert db.query(PostMedia).filter(PostMedia.post_id == (shadow.id if on_shadow else sent.id)).count() == 20


def test_attach_past_the_networks_limit_is_refused(client, db, user, as_user, r2, fake_adk, fake_redis):
    sid, photos = _chat(db, user, fake_adk, [make_session_post(id="p1", content_platform="bluesky")], count=5)
    for photo in photos[:4]:
        assert _attach(client, as_user, photo, sid, "p1").status_code == 200
    full = _attach(client, as_user, photos[4], sid, "p1")
    assert full.status_code == 422 and full.json()["code"] == "chat_photo_post_full"
    assert "Bluesky takes 4 photos" in full.json()["detail"]
    assert (full.json()["platform"], full.json()["limit"]) == ("Bluesky", 4)


def test_attach_waits_out_a_turn_and_scopes_to_the_caller(
    client, db, user, second_user, as_user, r2, fake_adk, fake_redis,
):
    sid, (photo,) = _chat(db, user, fake_adk, [make_session_post(id="p1")])
    assert try_acquire_user_task(str(user.id), sid, "task-live")
    with patch("celery.result.AsyncResult", return_value=SimpleNamespace(status="STARTED")):
        busy = _attach(client, as_user, photo, sid, "p1")
    assert busy.status_code == 409 and busy.json()["code"] == "generation_in_progress"
    clear_task_keys(str(user.id), sid, "task-live")

    assert _attach(client, auth_headers(second_user), photo, sid, "p1").status_code == 404
    assert _attach(client, as_user, photo, sid, "nope").status_code == 404
    unknown = _attach(client, as_user, str(uuid.uuid4()), sid, "p1")
    assert unknown.status_code == 404 and unknown.json()["code"] == "chat_photo_unavailable"


def test_attach_numbers_an_image_drawn_after_its_turn_was_stopped(
    client, db, user, as_user, r2, fake_adk, fake_redis,
):
    """A generated image that finished after Stop has no chat number until the next turn:
    its Add to post numbers it (the next ``n``) and writes it with the attach."""
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
    from app.models.image_generation import ImageGeneration

    sid, (sent,) = _chat(db, user, fake_adk, [make_session_post(id="p1")])
    late, stray = uuid.uuid4(), uuid.uuid4()
    now = datetime.now(timezone.utc)
    for pid in (late, stray):
        key = f"{user.id}/chat/{pid}.jpg"
        r2_storage.upload_bytes(key, image_bytes(pid.hex), "image/jpeg")
        db.add(ChatAttachment(
            id=pid, user_id=user.id, session_id=sid, r2_key=key, incoming_key=f"chat-incoming/{user.id}/{pid}",
            public_url=f"{settings.r2_public_url}/{key}", mime_type="image/jpeg", file_size=900, width=10,
            height=10, status="uploaded", sent_at=now, expires_at=now + timedelta(days=30),
        ))
    gen = ImageGeneration(
        id=uuid.uuid4(), user_id=user.id, prompt="a lighthouse", model="google/gemini-nano-banana-3",
        aspect="1:1", status="succeeded", price_credits=14, credits_charged=12, idempotency_key=uuid.uuid4(),
        session_id=sid, references=[], chat_attachment_id=late, finished_at=now,
    )
    db.add(gen)
    db.commit()
    fake_adk.raw(user.id, sid).state[ACTION_CARDS_LOG_KEY] = [{"ts": 1.0, "cards": [{"kind": "image", "generation": {"id": str(gen.id)},
                                                          "reason_code": "stopped"}]}]

    # A chat photo that is neither numbered nor a generated image of this chat stays refused.
    refused = _attach(client, as_user, str(stray), sid, "p1")
    assert refused.status_code == 404 and refused.json()["code"] == "chat_photo_unavailable"

    res = _attach(client, as_user, str(late), sid, "p1")
    assert res.status_code == 200, res.text
    assert res.json()["added"] is True and res.json()["photo_n"] == 2
    after = fake_adk.raw_state(user.id, sid)
    assert [(e["n"], e["id"]) for e in after["chat_photos"]] == [(1, sent), (2, str(late))]
    assert after["posts"][0]["media_rev"] == 1
    assert res.json()["media"][0]["file_name"].startswith("chat-photo-2-")


# ───: a thread's part, and the card's Replace ─────────────────────
def test_attach_takes_a_threads_part_and_refuses_one_it_has_not(client, db, user, as_user, r2, fake_adk, fake_redis):
    from app.models.post_media import PostMedia
    from tests.factories import make_thread_post

    draft = make_thread_post(db, user, parts=["one", "two", "three"], status="draft")
    db.commit()
    sid, (photo,) = _chat(db, user, fake_adk, [make_session_post(id="p1", saved_draft_id=str(draft.id),
                                                                 parts=["one", "two", "three"])])

    def attach(part):
        return client.post(f"/api/chat-attachments/{photo}/attach", headers=as_user,
                           json={"session_id": sid, "post_id": "p1", "part": part})

    assert attach(2).status_code == 200
    [media] = db.query(PostMedia).filter(PostMedia.post_id == draft.id).all()
    assert media.segment_id == sorted(draft.segments, key=lambda s: s.position)[0].id
    # The same photo on another part is another attachment; on the same part it is there already.
    assert attach(2).json()["added"] is False
    assert attach(3).json()["added"] is True
    gone = attach(4)
    assert gone.status_code == 422 and gone.json()["code"] == "part_out_of_range"
    assert attach(0).status_code == 422
    assert db.query(PostMedia).filter(PostMedia.post_id == draft.id).count() == 2


def _family(fake_adk, user, sid, photos):
    """Photo 2 made a version of photo 1."""
    state = fake_adk.raw_state(user.id, sid)
    entries = [dict(e) for e in state["chat_photos"]]
    entries[1]["version_of"] = photos[0]
    fake_adk.seed(user.id, session_id=sid, state={**state, "chat_photos": entries})


def _replace(client, headers, photo, sid, post_ids=None):
    body = {"session_id": sid, **({} if post_ids is None else {"post_ids": post_ids})}
    return client.post(f"/api/chat-attachments/{photo}/replace", headers=headers, json=body)


def test_replace_swaps_every_post_holding_another_version(client, db, user, as_user, r2, fake_adk, fake_redis):
    sid, photos = _chat(db, user, fake_adk, [make_session_post(id=f"p{i}") for i in (1, 2, 3, 4)], count=2)
    for p in ("p1", "p2", "p3"):
        assert _attach(client, as_user, photos[0], sid, p).status_code == 200
    _family(fake_adk, user, sid, photos)

    body = _replace(client, as_user, photos[1], sid).json()

    assert body["photo_n"] == 2 and [(p["number"], p["replaced"], p["code"]) for p in body["posts"]] == [
        (1, 1, None), (2, 1, None), (3, 1, None)]
    assert all(len(p["media"]) == 1 and p["media"][0]["file_name"].startswith("chat-photo-2-") for p in body["posts"])
    state = fake_adk.raw_state(user.id, sid)
    assert [p.get("media_rev") for p in state["posts"]] == [2, 2, 2, None]
    # A second press finds nothing left; named posts answer each on its own, partial or whole.
    assert _replace(client, as_user, photos[1], sid).json()["posts"] == []
    back = _replace(client, as_user, photos[0], sid, ["p2", "p4"]).json()
    assert [(p["post_id"], p["replaced"], p["code"]) for p in back["posts"]] == [("p2", 1, None), ("p4", 0, "no_version")]
    none = _replace(client, as_user, photos[0], sid, ["p4", "gone"])
    assert none.status_code == 409 and none.json()["code"] == "no_version"


def test_replace_never_changes_a_post_that_went_out(client, db, user, as_user, r2, fake_adk, fake_redis):
    from app.models.post_media import PostMedia

    draft = make_post(db, user, content="saved", status="draft")
    db.commit()
    sid, photos = _chat(db, user, fake_adk, [make_session_post(id="p1", saved_draft_id=str(draft.id)),
                                             make_session_post(id="p2")], count=2)
    for p in ("p1", "p2"):
        assert _attach(client, as_user, photos[0], sid, p).status_code == 200
    _family(fake_adk, user, sid, photos)
    draft.status = "published"
    db.commit()

    named = _replace(client, as_user, photos[1], sid, ["p1"])
    assert named.status_code == 409 and named.json()["code"] == "post_closed"
    assert [p["post_id"] for p in _replace(client, as_user, photos[1], sid).json()["posts"]] == ["p2"]
    [kept] = db.query(PostMedia).filter(PostMedia.post_id == draft.id).all()
    assert kept.file_name.startswith("chat-photo-1-")


def test_replace_refuses_a_foreign_photo_a_foreign_chat_and_a_running_turn(client, db, user, as_user, r2, fake_adk, fake_redis):
    from tests.factories import make_user

    sid, photos = _chat(db, user, fake_adk, [make_session_post(id="p1")], count=2)
    assert _attach(client, as_user, photos[0], sid, "p1").status_code == 200
    _family(fake_adk, user, sid, photos)
    other = make_user(db)
    db.commit()
    assert _replace(client, auth_headers(other), photos[1], sid).status_code == 404
    assert _replace(client, as_user, str(uuid.uuid4()), sid).json()["code"] == "chat_photo_unavailable"
    assert try_acquire_user_task(str(user.id), sid, "task-live")
    busy = _replace(client, as_user, photos[1], sid)
    assert busy.status_code == 409 and busy.json()["code"] == "generation_in_progress"
