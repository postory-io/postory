"""An AI video in a chat — its target, "Video N", its cards and the agent's offer.

The chat target stores one sent chat video and one library file, also on a replay; the video is numbered in the
chat's one numbering with its images, by each caller of ``chat_turn.late`` (the session's read, the next send, a
removal, Add to post); Add to post keeps the post's network rules; a board post's video is that chat's too; the
agent's ``video`` card is priced (its start in the turn: ``test_video_turns``); its Generate pressed twice makes one
generation, and the session's read shows the card offer → running → made. ``generate``, the prompt writer and the
image provider are stubbed; R2 is moto. No model call.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.agents.graph.agent_v2.actions import VideoAction
from app.agents.graph.agent_v2.video_adapters import check_video, run_video
from app.agents.graph.pipeline.video_offer_card import build_card
from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
from app.models.chat_attachment import ChatAttachment
from app.models.media_asset import MediaAsset
from app.models.post_media import PostMedia
from app.models.video_generation import VideoGeneration
from app.services.chat_attachments import registry
from app.services.images import generate as image_generate
from app.services.images import jobs as image_jobs
from app.services.images.models import IMAGE_MODELS
from app.services.sessions import invalidate_messages_cache
from app.services.videos import generate, jobs, pipeline, prompt_writer, store
from app.services.videos.generate import JobStatus
from app.services.videos.models import DEFAULT_MODEL, VIDEO_MODELS, price_credits
from tests.factories import make_credit_purchase, make_post, make_post_media
from tests.factories.adk_sessions import fake_adk, make_session_post, make_session_state  # noqa: F401
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.unit.mcp._media_support import encoded
from tests.unit.services.test_video_container import moov_at_end

pytestmark = pytest.mark.integration

GROK = VIDEO_MODELS["x-ai/grok-imagine-video-1.5-lite"]
NANO = IMAGE_MODELS["google/gemini-nano-banana-3"]
MP4 = moov_at_end(seconds=1, width=480, height=480)


class Killed(BaseException):
    """A worker killed mid-step: no ``except Exception`` on the way undoes anything."""


@pytest.fixture(autouse=True)
def provider(monkeypatch):
    state = {"submits": 0, "images": 0}

    def submit(body):
        state["submits"] += 1
        return f"job-{state['submits']}"

    def download(job_id, dest_path, max_bytes=None, *, url=None, client=None):
        with open(dest_path, "wb") as fh:
            fh.write(MP4)
        return len(MP4)

    def draw(prompt, model, aspect, **kw):
        state["images"] += 1
        return image_generate.ProviderImage(data=encoded("PNG", (64 + state["images"], 64)),
                                            cost_usd=Decimal("0.0391"))

    monkeypatch.setattr(generate, "submit", submit)
    monkeypatch.setattr(generate, "status", lambda job_id: JobStatus("completed", None, Decimal("0.02"), None))
    monkeypatch.setattr(generate, "download", download)
    monkeypatch.setattr(prompt_writer, "write",
                        lambda *a, **k: prompt_writer.Written("A cat walks across a desk. No text on screen.", None))
    monkeypatch.setattr(image_generate, "call_provider", draw)
    return state


@pytest.fixture()
def queue(monkeypatch):
    q = {"submit": [], "poll": []}
    monkeypatch.setattr(jobs, "enqueue_submit", lambda gid, **kw: q["submit"].append((str(gid), kw)))
    monkeypatch.setattr(jobs, "enqueue_poll", lambda gid, countdown: q["poll"].append((str(gid), countdown)))
    monkeypatch.setattr(pipeline, "revive", lambda db, row: False)  # no worker in a test
    return q


@pytest.fixture()
def chat(db, user, fake_adk, fake_redis, r2, queue):  # noqa: F811
    # On its own Redis: a turn sent on the shared test one stays in its queue, and a full queue refuses every send.
    make_credit_purchase(db, user, credits=500)
    db.execute(text(
        "CREATE TABLE IF NOT EXISTS sessions (app_name VARCHAR(128) NOT NULL, user_id VARCHAR(128) NOT NULL, "
        "id VARCHAR(128) NOT NULL, state JSONB NOT NULL, create_time TIMESTAMP NOT NULL, "
        "update_time TIMESTAMP NOT NULL, PRIMARY KEY (app_name, user_id, id))"
    ))
    return Chat(db, user, fake_adk, queue)


class Chat:
    def __init__(self, db, user, adk, queue):
        self.db, self.user, self.adk, self.queue = db, user, adk, queue

    def seed(self, posts=(), **state) -> str:
        sid = self.adk.seed(self.user.id, state=make_session_state(_user_id=str(self.user.id), posts=list(posts),
                                                                   **state))
        self.save(sid)
        return sid

    def save(self, sid):
        at = datetime.now(timezone.utc).replace(tzinfo=None)
        state = json.dumps(self.adk.raw_state(self.user.id, sid), default=str)
        self.db.execute(text(
            "INSERT INTO sessions VALUES ('postory', :u, :i, CAST(:s AS JSONB), :t, :t) "
            "ON CONFLICT (app_name, user_id, id) DO UPDATE SET state = CAST(:s AS JSONB)"),
            {"u": str(self.user.id), "i": sid, "s": state, "t": at})
        self.db.commit()

    def state(self, sid) -> dict:
        return self.adk.raw_state(self.user.id, sid)

    def ask(self, sid=None, **over) -> VideoGeneration:
        args = dict(model=GROK.id, prompt="a cat on a desk", aspect="1:1", duration_s=1,
                    resolution="720p" if "seedance" in str(over.get("model")) else "480p",
                    target="chat", session_id=sid, idempotency_key=uuid.uuid4())
        args.update(over)
        row, created = jobs.request_generation(self.db, self.user, **args)
        assert created
        return row

    def submit(self, row) -> None:
        gid, kwargs = self.queue["submit"][-1]
        assert gid == str(row.id) and pipeline.run_submit(self.db, row.id, **kwargs) == "running"

    def finish(self, row) -> VideoGeneration:
        assert pipeline.run_poll(self.db, row.id) == "succeeded"
        self.db.expire_all()
        return self.db.get(VideoGeneration, row.id)

    def make(self, sid=None, **over) -> VideoGeneration:
        row = self.ask(sid, **over)
        self.submit(row)
        return self.finish(row)

    def event(self, sid, author, content, at):
        from google.adk.events import Event
        from google.genai import types

        self.adk.raw(self.user.id, sid).events.append(Event(
            invocation_id=f"inv-{at}", author=author, timestamp=at,
            content=types.Content(role="user" if author == "user" else "model", parts=[types.Part(text=content)])))

    def draw(self, post) -> object:
        from app.models.image_generation import ImageGeneration

        row, created = image_jobs.request_generation(
            self.db, self.user, post_id=post.id, segment_id=None, prompt="a lime on a desk", model_id=NANO.id,
            aspect="1:1", idempotency_key=uuid.uuid4())
        assert created and image_jobs.run_generation(self.db, row.id) == "succeeded"
        self.db.expire_all()
        return self.db.get(ImageGeneration, row.id)


def read(client, headers, sid) -> list[dict]:
    invalidate_messages_cache(sid)
    res = client.get(f"/api/sessions/{sid}", headers=headers)
    assert res.status_code == 200, res.text
    return res.json()["messages"]


def photo(n) -> dict:
    later = (datetime.now(timezone.utc) + timedelta(days=20)).isoformat()
    return {"n": n, "id": str(uuid.uuid4()), "url": f"https://cdn/p{n}.jpg", "r2_key": f"k{n}", "mime": "image/jpeg",
            "expires_at": later}


def board_post(post, pid="p1", **extra) -> dict:
    return make_session_post(id=pid, saved_draft_id=str(post.id), **extra)


def _ledger(db, user):
    from app.models.credit_transaction import CreditTransaction

    return db.query(CreditTransaction).filter(CreditTransaction.user_id == user.id,
                                              CreditTransaction.kind == "video").all()


# ─── the chat target ──────────────────────────────────────────────────────────
def test_a_chat_target_needs_its_own_chat(db, user, chat):
    from fastapi import HTTPException

    for over, code, status in ((dict(session_id=None), "session_required", 422),
                               (dict(session_id="nope"), "session_not_found", 404)):
        with pytest.raises(HTTPException) as raised:
            chat.ask(**over)
        assert (raised.value.status_code, raised.value.detail["code"]) == (status, code)


# ─── Video N, by each caller of late ──────────────────────────────────────────
def test_video_n_takes_the_next_number_with_images_in_time_order(client, db, user, chat, as_user, fake_redis):
    from app.services.sessions.chat import _adopt_late_images

    post = make_post(db, user, content="one")
    sid = chat.seed([board_post(post)], chat_photos=[photo(1), photo(2)])
    video = chat.make(sid)
    image = chat.draw(post)
    messages = read(client, as_user, sid)
    assert [m["id"] for m in messages] == [f"video:{video.id}", f"image:{image.id}"]
    card = messages[0]["cards"][0]
    assert messages[0]["content"] == "Video 3 is ready." and card["kind"] == "video"
    assert card["video"]["video_n"] == 3 and card["video"]["chat_attachment_id"] == str(video.chat_attachment_id)
    assert card["video"]["url"] and card["video"]["generation"]["status"] == "succeeded"
    assert card["video"]["target"] == "chat" and card["video"]["model"] == GROK.id
    assert messages[1]["cards"][0]["photo_n"] == 4
    # Read twice, numbered once; the next send writes what the read showed.
    assert read(client, as_user, sid) == messages
    delta = asyncio.run(_adopt_late_images(db, user.id, sid, chat.state(sid)))
    entries = delta[registry.REGISTRY_KEY]
    assert [e["n"] for e in entries] == [1, 2, 3, 4]
    assert entries[2]["ai_video"] is True and entries[2]["mime"] == "video/mp4" and entries[2]["prompt"]
    chat.state(sid).update(delta)
    assert read(client, as_user, sid) == messages
    assert asyncio.run(_adopt_late_images(db, user.id, sid, chat.state(sid))) == {}


def test_the_agent_knows_the_video_and_never_takes_it_as_a_start_photo(db, user, chat):
    from app.agents.graph.pipeline.photo_notes import notes
    from app.services.images import chat_turn

    sid = chat.seed(chat_photos=[photo(1)])
    video = chat.make(sid)
    state = chat_turn.late(db, user.id, sid, chat.state(sid)).over(chat.state(sid))
    note = notes(state)[str(video.chat_attachment_id)]
    assert "AI video" in note["summary"] and "NOT watched" in note["summary"]
    action = VideoAction(kind="video", quote="", prompt="", start_photo=2, model="grok-imagine-lite")
    [result] = asyncio.run(_collect(run_video(SimpleNamespace(state=state), action, {})))
    assert result.ok is False and result.code == "no_start_photo" and "Video 2" in result.text
    assert not state.get(ACTION_CARDS_LOG_KEY) or all(
        c.get("kind") != "video_offer" for e in state[ACTION_CARDS_LOG_KEY] for c in e.get("cards") or [])


def test_a_removal_before_it_was_numbered_keeps_its_number(client, db, user, chat, as_user, fake_redis):
    sid = chat.seed(chat_photos=[photo(1)])
    video = chat.make(sid)
    assert client.delete(f"/api/chat-attachments/{video.chat_attachment_id}", headers=as_user).status_code == 204
    state = chat.state(sid)
    assert [e["n"] for e in state[registry.REGISTRY_KEY]] == [1, 2]
    assert state[registry.REMOVED_KEY] == [str(video.chat_attachment_id)]
    [message] = read(client, as_user, sid)
    assert message["cards"][0]["video"]["url"] is None and message["cards"][0]["video"]["video_n"] == 2
    # Its library file stays.
    assert db.get(MediaAsset, video.asset_id).deleted_at is None


def test_add_to_post_numbers_it_and_keeps_the_networks_rules(client, db, user, chat, as_user, fake_redis):
    empty, with_image = make_post(db, user, content="one"), make_post(db, user, content="two")
    make_post_media(db, with_image, media_type="image")
    db.commit()
    sid = chat.seed([board_post(empty), board_post(with_image, "p2")])
    video = chat.make(sid)
    url = f"/api/chat-attachments/{video.chat_attachment_id}/attach"
    put = client.post(url, headers=as_user, json={"session_id": sid, "post_id": "p1"})
    assert put.status_code == 200, put.text
    assert put.json()["added"] is True and put.json()["photo_n"] == 1
    [media] = db.query(PostMedia).filter(PostMedia.post_id == empty.id).all()
    assert media.media_type == "video" and media.asset_id == video.asset_id
    state = chat.state(sid)
    assert [e["id"] for e in state[registry.REGISTRY_KEY]] == [str(video.chat_attachment_id)]
    assert [e["id"] for e in state[ACTION_CARDS_LOG_KEY]] == [f"video:{video.id}"]
    [message] = read(client, as_user, sid)
    assert [p["session_post_id"] for p in message["cards"][0]["video"]["placed_on"]] == ["p1"]
    # X takes no video beside an image: refused, nothing added.
    refused = client.post(url, headers=as_user, json={"session_id": sid, "post_id": "p2"})
    assert refused.status_code >= 400 and refused.status_code != 500, refused.text
    assert db.query(PostMedia).filter(PostMedia.post_id == with_image.id, PostMedia.media_type == "video").count() == 0


# ─── the agent's offer, its click and its card ────────────────────────────────
async def _collect(gen) -> list:
    return [item async for item in gen]


def test_an_offer_refuses_what_it_cannot_make():
    card, lines = build_card()
    assert card is None and lines
    # A setting the named model can't make is said and replaced by one it makes (every model takes every shape now,
    # so a resolution: Seedance 2.6 Flash makes no 480p).
    card, lines = build_card(prompt="waves", model="bytedance/seedance-2.6-flash", resolution="480p")
    assert card["video"]["resolution"] == "720p" and "480p" in lines[0]


def test_the_video_action_is_checked_against_the_chat():
    state = make_session_state(chat_photos=[photo(1)])
    action = VideoAction(kind="video", quote="", prompt="x", model="sora", start_photo=7)
    codes = {e.get("code") for e in check_video(state, 0, action, [action])}
    assert {"unknown_video_model", "no_such_photo"} <= codes


def test_a_regenerate_after_the_offer_was_made_is_a_video_of_its_own(client, db, user, chat, as_user, fake_redis):
    """The Options… window's "Edit settings & regenerate" sends no ``offer_id`` once the offer's video
    is made: the edited clip is made (never the old one answered back), its own "Video 2" message; the offer's card
    keeps its first video."""
    sid = chat.seed()
    card, _ = build_card(prompt="a cat on a desk", model=GROK.id, aspect="1:1", seconds=1)
    _offered(chat, sid, card)
    offer = uuid.UUID(card["offer_id"])
    first = chat.make(sid, offer_id=offer)
    res = client.post("/api/videos/generate", headers=as_user, json={
        "model": GROK.id, "prompt": "a cat on a desk, at night", "aspect": "1:1", "duration_s": 1,
        "resolution": "480p", "target": "chat", "session_id": sid, "idempotency_key": str(uuid.uuid4())})
    assert res.status_code == 202 and res.json()["id"] != str(first.id), res.text
    second = db.get(VideoGeneration, uuid.UUID(res.json()["id"]))
    chat.submit(second)
    second = chat.finish(second)
    messages = read(client, as_user, sid)
    shown = _offer(messages)
    assert shown["generation"]["id"] == str(first.id) and shown["video_n"] == 1
    [own] = [c for m in messages if (m.get("id") or "") == f"video:{second.id}" for c in m.get("cards") or []]
    assert own["kind"] == "video" and own["video"]["video_n"] == 2 and own["video"]["prompt"] == "a cat on a desk, at night"


def test_a_new_take_from_a_made_videos_edit_stands_at_the_chats_end_at_once(client, db, user, chat, as_user, fake_redis):
    """A made video's Edit starts a new take: its own checked card at once (a reload mid-make keeps its progress), the
    video in its place once made, never a second message; pressed twice it is one."""
    sid = chat.seed()
    chat.make(sid)
    body = {"source": "chat_card", "model": GROK.id, "prompt": "A cat runs across a desk.", "prompt_as_is": True,
            "aspect": "1:1", "duration_s": 1, "resolution": "480p", "target": "chat", "session_id": sid,
            "card_session_id": sid, "idempotency_key": str(uuid.uuid4())}
    res = client.post("/api/videos/generate", headers=as_user, json=body)
    assert res.status_code == 202, res.text
    assert client.post("/api/videos/generate", headers=as_user, json=body).json()["id"] == res.json()["id"]
    row = db.get(VideoGeneration, uuid.UUID(res.json()["id"]))
    card = _offer(read(client, as_user, sid))
    assert card["confirm"] and card["sent_prompt"] == body["prompt"] and card["generation"]["status"] == "queued"
    chat.submit(row)
    row = chat.finish(row)
    messages = read(client, as_user, sid)
    assert _offer(messages)["video_n"] == 2
    assert not [m for m in messages if m.get("id") == f"video:{row.id}"]
    stranger = client.post("/api/videos/generate", headers=as_user, json={
        **body, "idempotency_key": str(uuid.uuid4()), "card_session_id": "nope"})
    assert stranger.status_code == 404 and "session_not_found" in stranger.text


def test_an_offer_whose_worker_died_tries_again(client, db, user, chat, as_user, fake_redis):
    """An open generation past the stale line (a dead worker's) holds the offer no longer."""
    sid = chat.seed()
    card, _ = build_card(prompt="a cat on a desk", model=GROK.id, aspect="1:1", seconds=1)
    _offered(chat, sid, card)
    offer = uuid.UUID(card["offer_id"])
    dead = chat.ask(sid, offer_id=offer)
    db.query(VideoGeneration).filter(VideoGeneration.id == dead.id).update(
        {"created_at": datetime.now(timezone.utc) - jobs.VIDEO_STALE_AFTER - timedelta(minutes=1)})
    db.commit()
    row, created = jobs.request_generation(
        db, user, model=GROK.id, prompt="a cat on a desk", aspect="1:1", duration_s=1, resolution="480p",
        target="chat", session_id=sid, idempotency_key=uuid.uuid4(), offer_id=offer)
    assert created and row.id != dead.id
    # A start with no offer is never answered by an offer's row.
    plain, created = jobs.request_generation(
        db, user, model=GROK.id, prompt="a cat on a desk", aspect="1:1", duration_s=1, resolution="480p",
        target="chat", session_id=sid, idempotency_key=uuid.uuid4())
    assert created and plain.id != row.id and plain.offer_id is None


def generation_holds_of(db, user):
    from app.services.plan_limits.generation_holds import generation_holds

    return generation_holds(db, user.id)


def _offer(messages) -> dict:
    [card] = [c for m in messages for c in m.get("cards") or [] if c["kind"] == "video_offer"]
    return card["video"]


def _offered(chat, sid, card) -> None:
    """``card`` logged on the reply of a chat's first turn."""
    now = time.time()
    chat.event(sid, "user", "make a video of a cat", now - 60)
    chat.event(sid, "posts_wf", "Here's the video to make.", now - 50)
    chat.state(sid)[ACTION_CARDS_LOG_KEY] = [{"ts": now - 51, "cards": [card]}]


def test_the_send_response_shows_the_made_card_as_the_get_does(client, db, user, chat, as_user, fake_redis,
                                                                monkeypatch):
    """QA round 1: the next message's POST answered the made card with ``generation`` null."""
    from app.api.routes import sessions_chat

    sid = chat.seed()
    card, _ = build_card(prompt="a cat on a desk", model=GROK.id, aspect="1:1", seconds=1)
    _offered(chat, sid, card)
    offer = uuid.UUID(card["offer_id"])
    row = chat.make(sid, offer_id=offer, idempotency_key=offer)

    async def no_turn(db_, user_, sid_, session, data):
        # As the send does before it queues the turn: the chat's late videos numbered (``_adopt_late_images``).
        from app.services.sessions.chat import _adopt_late_images

        chat.state(sid).update(await _adopt_late_images(db_, user_.id, sid_, chat.state(sid)))
        return "t-1"

    monkeypatch.setattr(sessions_chat, "dispatch_turn", no_turn)
    invalidate_messages_cache(sid)
    res = client.post(f"/api/sessions/{sid}/messages", headers=as_user, json={"message": "thanks"})
    assert res.status_code == 200, res.text
    sent = _offer(res.json()["session"]["messages"])
    assert sent["generation"]["id"] == str(row.id) and sent["generation"]["status"] == "succeeded"
    assert sent["url"] and sent["video_n"] == 1
