"""The chat composer's Generate video as a turn — ``POST /api/sessions/{id}/messages`` with
``intent="generate_video"`` and ``video``.

The send writes the user's message (words + photos) and starts one generation (the words as typed are its
prompt, the message's photo its start frame, the chat — or a board post — its target); no agent turn is queued,
no model runs, the slot is released. The same message again makes nothing twice. Refusals are the send's error
with nothing generated or written. The ``video`` card sits under the message: running, then "Video N".
``generate`` and the prompt writer are stubbed (``test_video_chat``'s fixtures); R2 is moto. No model call.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from app.agents.shared.constants import ACTION_CARDS_LOG_KEY, TURN_INTENT_KEY
from app.edition_text import sold
from app.models.chat_attachment import ChatAttachment
from app.models.video_generation import VideoGeneration
from app.services.chat_attachments import registry
from app.services.coded_http_error import CodedHTTPException
from app.services.task_redis import get_session_task
from tests.factories import make_post
from tests.factories.adk_sessions import make_session_post
from tests.integration.api.test_video_chat import (  # noqa: F401  (fixtures)
    GROK, Chat, _ledger, board_post, chat, fake_adk, fake_redis, provider, queue, r2, read,
)

pytestmark = pytest.mark.integration


@pytest.fixture()
def dispatched(monkeypatch):
    from tests.support.turns import record_turns

    return record_turns(monkeypatch)


def photo(db, user, *, session_id=None) -> str:
    """A confirmed chat photo of ``user``, its bytes in (fake) R2: the worker reads a start frame."""
    from app.services import r2_storage
    from tests.unit.mcp._media_support import encoded

    photo_id = uuid.uuid4()
    r2_storage.upload_bytes(f"{user.id}/chat/{photo_id}.jpg", encoded("JPEG", (48, 48)), "image/jpeg")
    db.add(ChatAttachment(
        id=photo_id, user_id=user.id, r2_key=f"{user.id}/chat/{photo_id}.jpg",
        incoming_key=f"chat-incoming/{user.id}/{photo_id}", public_url=f"http://media/{user.id}/chat/{photo_id}.jpg",
        mime_type="image/jpeg", file_size=10, width=40, height=30, status="uploaded", session_id=session_id,
    ))
    db.commit()
    return str(photo_id)


def video(**over) -> dict:
    body = {"model": GROK.id, "aspect": "1:1", "duration_s": 1, "resolution": "480p"}
    body.update(over)
    return body


def send(client, sid, headers, *, message="a cat walks across a desk /slow @brand", **body):
    body.setdefault("client_turn_id", f"ct-{uuid.uuid4()}")
    return client.post(f"/api/sessions/{sid}/messages",
                       json={"message": message, "intent": "generate_video", **body}, headers=headers)


def code_of(response) -> str:
    body = response.json()
    return body.get("code") or (body.get("detail") or {}).get("code")


def rows(db, user) -> list[VideoGeneration]:
    db.expire_all()
    return db.query(VideoGeneration).filter(VideoGeneration.user_id == user.id).all()


def agent_requests(db, user) -> int:
    return db.execute(text("SELECT count(*) FROM agent_requests WHERE user_id = :u"), {"u": user.id}).scalar()


def test_the_messages_photos_are_its_frames_in_order(client, db, user, as_user, chat: Chat, dispatched):
    """The first photo is the start, the second the end — refused, never dropped, where the model
    takes no end; more photos than frames refused."""
    sid = chat.seed()
    first, second, third = photo(db, user), photo(db, user), photo(db, user)
    seedance = "bytedance/seedance-2.6"

    no_end = send(client, sid, as_user, video=video(), attachment_ids=[first, second])  # Grok takes a start only
    assert no_end.status_code == 422 and code_of(no_end) == "frame_not_supported", no_end.text
    three = send(client, sid, as_user, video=video(model=seedance, aspect="9:16", duration_s=4, resolution="720p"),
                 attachment_ids=[first, second, third])
    assert three.status_code == 422 and code_of(three) == "too_many_frames", three.text
    stray = send(client, sid, as_user, video=video(start_frame={"kind": "chat_photo", "id": first}),
                 attachment_ids=[first, second])
    assert stray.status_code == 422 and code_of(stray) == "too_many_frames", stray.text
    assert rows(db, user) == []

    # Seedance takes both (was Veo, retired); it offers its card to check, nothing started.
    both = video(model=seedance, aspect="9:16", duration_s=4, resolution="720p")
    ok = send(client, sid, as_user, video=both, attachment_ids=[second, first])
    assert ok.status_code == 200, ok.text
    assert rows(db, user) == []
    card = read(client, as_user, sid)[1]["cards"][0]["video"]
    assert (card["start_frame"]["id"], card["end_frame"]["id"]) == (second, first)
    assert (card["start_frame"]["n"], card["end_frame"]["n"]) == (1, 2)


def test_a_video_turn_without_a_key_needs_its_client_turn_id(client, db, user, as_user, chat: Chat, dispatched):
    sid = chat.seed()
    key = str(uuid.uuid4())
    assert send(client, sid, as_user, video=video(idempotency_key=key), client_turn_id="a").status_code == 200
    assert send(client, sid, as_user, video=video(idempotency_key=key), client_turn_id="b").status_code == 200
    assert len(rows(db, user)) == 1
    bare = client.post(f"/api/sessions/{sid}/messages", headers=as_user,
                       json={"message": "x", "intent": "generate_video", "video": video()})
    assert bare.status_code == 422 and code_of(bare) == "idempotency_key_required"


def test_the_shape_of_a_video_turn(client, user, as_user, chat: Chat):
    sid = chat.seed()
    url = f"/api/sessions/{sid}/messages"
    image = {"prompt": "x", "model": "m", "aspect": "1:1", "references": [], "target": {"kind": "chat"},
             "idempotency_key": str(uuid.uuid4())}
    cases = [
        {"message": "x", "intent": "generate_video"},  # no video
        {"message": "x", "video": video()},  # a video with no intent
        {"message": "x", "intent": "generate_video", "video": video(), "image": image},  # both
        {"message": "x", "intent": "generate_image", "video": video(), "image": image},
        {"message": "x", "intent": "generate_video", "video": video(replace_media_id=str(uuid.uuid4()))},
    ]
    for body in cases:
        assert client.post(url, json=body, headers=as_user).status_code == 422, body


@pytest.mark.parametrize("main_gone", [False, True])
def test_a_video_turn_links_its_new_shadow_on_the_board_as_it_is_under_the_slot(
    client, db, user, as_user, chat: Chat, dispatched, monkeypatch, main_gone,
):
    """The card saved while the send waited for the slot, the accounts this send pins (or takes off a disconnected
    main one) and the target's new shadow all stay on the board."""
    from app.services.sessions import chat as chat_service
    from tests.factories import make_x_connection

    kept = str(make_x_connection(db, user).id)
    db.commit()
    main = str(uuid.uuid4()) if main_gone else kept
    sid = chat.seed([make_session_post(id="p1", post="old one"), make_session_post(id="p2", post="old two")],
                    social_connection_id=main, social_connection_platform="x",
                    social_connection_ids=list(dict.fromkeys([main, kept])))

    async def _the_save_lands(_sid):
        for post in chat.state(sid)["posts"]:
            post["post"] = post["post"].replace("old", "new")

    monkeypatch.setattr(chat_service, "_wait_for_edit_save", _the_save_lands)

    sent = send(client, sid, as_user, video=video(target={"kind": "post", "post_id": "p2"}))

    assert sent.status_code == 200, sent.text
    [row] = rows(db, user)
    first, second = chat.state(sid)["posts"]
    assert (first["post"], second["post"]) == ("new one", "new two")
    assert first["db_post_id"] is None and second["db_post_id"] == str(row.post_id)
    for post in (first, second):
        assert post["social_connection_id"] == (None if main_gone else kept)
        assert bool(post.get("accounts_cleared")) is main_gone


# ─── S6b: the agent's video, asked for in words and started in the turn ──────
@pytest.fixture(autouse=True)
def no_skill_router(monkeypatch):
    """The submit's skill router (a model call) picks none: no model call in a test."""
    from app.services.videos import skills

    monkeypatch.setattr(skills, "pick", lambda *a, **k: skills.Picked([], None))


SEEDANCE = "bytedance/seedance-2.6"
PILL = {"model": GROK.id, "aspect": "1:1", "duration_s": 1, "resolution": "480p"}
WORDS = "create a 1 second video of a cup of coffee"


def asked(client, sid, headers, *, message=WORDS, pill=PILL, photos=()) -> None:
    """The user's send of an agent turn, the Video pill in ``video_defaults``."""
    body = {"message": message, "client_turn_id": f"ct-{uuid.uuid4()}", "attachment_ids": list(photos)}
    if pill is not None:
        body["video_defaults"] = pill
    sent = client.post(f"/api/sessions/{sid}/messages", json=body, headers=headers)
    assert sent.status_code == 200, sent.text


def turn_state(chat: Chat, sid: str, message: str = WORDS) -> dict:
    """The state the agent turn runs on, as the runner has it."""
    from app.agents.shared.constants import RUN_SCOPE_KEY
    from app.services.sessions.messages import user_event_delta

    state = chat.state(sid)
    state.update(user_event_delta(state))  # the runner writes the user's message: its photos are this turn's
    state.update({"_session_id": sid, "_turn_message": message, RUN_SCOPE_KEY: "a1"})
    return state


def run(state, **action):
    import asyncio
    from types import SimpleNamespace

    from app.agents.graph.agent_v2.actions import VideoAction
    from app.agents.graph.agent_v2.video_adapters import run_video

    async def collect():
        return [item async for item in run_video(SimpleNamespace(state=state), VideoAction(kind="video", **action), {})]

    [result] = asyncio.run(collect())
    return result


def offers(state) -> list[dict]:
    return [c for e in state.get(ACTION_CARDS_LOG_KEY) or [] for c in e.get("cards") or []
            if c.get("kind") == "video_offer"]


def test_an_edit_over_its_hourly_limit_says_when_the_next_one_can_start(db, user, chat, monkeypatch):
    # MEDIA-08: the chat said "in a few minutes" while the server knew the wait was most of an hour.
    # Only edits have an hourly limit: AI videos have none.
    from app.services.sessions import video_turn
    from app.services.videos import edit

    monkeypatch.setattr(edit, "request_edit", lambda *_a, **_k: (_ for _ in ()).throw(CodedHTTPException(
        429, {"code": "rate_limited"}, code="rate_limited", fields={"retry_after": 45 * 60})))
    card = {"offer_id": str(uuid.uuid4()), "video": {
        "model": edit.EDIT_MODEL, "target": "chat", "price_credits": 0, "reference_videos": []}}
    made, code, _ = video_turn.start_offer(user.id, chat.seed(), {}, card, uuid.UUID(card["offer_id"]))
    assert (made, code) == (None, "rate_limited")
    assert video_turn.refusal_line(code, card) == (
        "You've reached the hourly limit on video edits. The next one can start in about 45 minutes.")
    left = (datetime.fromisoformat(card["video"]["generation"]["retry_at"]) - datetime.now(timezone.utc)).total_seconds()
    assert 44 * 60 < left <= 45 * 60 and rows(db, user) == []


def test_the_words_beat_the_pill_and_the_pill_beats_the_model_s_defaults():
    from app.agents.graph.agent_v2.actions import VideoAction
    from app.agents.graph.agent_v2.video_adapters import check_video, choice
    from app.agents.graph.pipeline.video_offer_card import build_card
    from app.agents.shared.constants import TURN_VIDEO_DEFAULTS_KEY
    from tests.factories.adk_sessions import make_session_state

    def state(message, pill):
        return make_session_state(**{"_turn_message": message, TURN_VIDEO_DEFAULTS_KEY: pill})

    def card(s, **action):
        a = VideoAction(kind="video", prompt="a cup of coffee", **action)
        assert check_video(s, 1, a, [a]) == []
        settings = choice(s, a)
        settings.pop("reference_videos")
        made, _lines = build_card(prompt=a.prompt, **settings)
        return made["video"]

    pill = {"model": SEEDANCE, "aspect": "9:16", "duration_s": 6, "resolution": "720p", "sound": True}
    # The pill alone.
    v = card(state("a video of coffee", pill))
    assert (v["model"], v["aspect"], v["duration_s"], v["resolution"]) == (SEEDANCE, "9:16", 6, "720p")
    # A model the words name beats the pill's.
    v = card(state("a video of coffee with grok-imagine-lite", pill), model="grok-imagine-lite",
             model_words="grok-imagine-lite")
    assert v["model"] == GROK.id and v["duration_s"] == 6
    # A length the words name that the pill's model can't make moves to one that makes it.
    v = card(state("a 1 second video of coffee", pill), seconds=1)
    assert v["duration_s"] == 1 and v["model"] == GROK.id
    # A skill's shape: the pill's stands.
    v = card(state("a video of coffee", pill), aspect="16:9", aspect_from_skill=True)
    assert v["aspect"] == "9:16"
    v = card(state("a widescreen video of coffee", pill), aspect="16:9")
    assert v["aspect"] == "16:9"
    # No pill: the default model (HappyWan) at its own defaults.
    from app.services.videos.models import DEFAULT_MODEL, VIDEO_MODELS

    v = card(state("a video of coffee", None))
    assert (v["model"], v["duration_s"]) == (DEFAULT_MODEL, VIDEO_MODELS[DEFAULT_MODEL].default_duration)


def test_a_second_photo_is_in_the_scene_never_an_end_frame_unless_the_words_name_one(
    client, db, user, as_user, chat: Chat, dispatched,
):
    """(was 12-02: the second photo the end): "the gift on this table" made the gift photo the clip's
    last frame. Now the other photos are what is in the scene; an end frame only by the words."""
    first, second = photo(db, user), photo(db, user)
    two = chat.seed()
    asked(client, two, as_user, photos=[first, second])  # the pill's Grok puts no photo into a scene
    state = turn_state(chat, two)
    result = run(state, prompt="coffee", quote="create a 1 second video")
    assert result.ok is False and result.code == "reference_photo_not_supported", result.text
    assert result.text.endswith("Pick one below.") and "Photo 1 and Photo 2" in result.text
    [card] = offers(state)  # its buttons: draw the frame first, or Seedance with them all
    assert card["video"]["generation"] == {"id": "", "status": "failed", "error_code": "reference_photo_not_supported",
                                           "price_credits": float(card["video"]["price_credits"]),
                                           "credits_charged": 0.0}
    assert card["video"]["start_frame"]["id"] == first and card["video"]["end_frame"] is None
    assert [p["id"] for p in card["video"]["reference_photos"]] == [second]
    assert rows(db, user) == [] and chat.queue["submit"] == []

    # Seedance takes them all into the scene, the first too (a frame would drop them): its card to check.
    seedance = {"model": SEEDANCE, "aspect": "9:16", "duration_s": 4, "resolution": "720p"}
    three = chat.seed()
    sent = [photo(db, user) for _ in range(3)]
    asked(client, three, as_user, photos=sent, pill=seedance)
    state = turn_state(chat, three)
    result = run(state, prompt="coffee", quote="create a 1 second video")
    assert result.ok is True, result.text
    [card] = offers(state)
    assert card["video"]["start_frame"] is None and card["video"]["end_frame"] is None
    assert [p["id"] for p in card["video"]["reference_photos"]] == sent and card["video"]["confirm"] is True
    assert rows(db, user) == [] and chat.queue["submit"] == []

    # The words name the end: both frames, in the order they name.
    ends = chat.seed()
    first, second = photo(db, user), photo(db, user)
    asked(client, ends, as_user, photos=[second, first], pill=seedance)
    state = turn_state(chat, ends)
    result = run(state, prompt="coffee", quote="create a 1 second video", start_photo=1, end_photo=2)
    assert result.ok is True, result.text
    [card] = offers(state)
    assert (card["video"]["start_frame"]["id"], card["video"]["end_frame"]["id"]) == (second, first)
    assert card["video"]["confirm"] is True and rows(db, user) == []

    # A model that starts at once (Grok; it takes no end frame — was Veo with both, retired) starts on the
    # named photo.
    from app.services.task_redis import clear_task_keys

    for done in (two, three, ends):
        clear_task_keys(str(user.id), done)  # their turns ended (the test's runner never ran them)
    now = chat.seed()
    second = photo(db, user)
    asked(client, now, as_user, photos=[second],
          pill={"model": GROK.id, "aspect": "9:16", "duration_s": 4, "resolution": "720p"})
    result = run(turn_state(chat, now), prompt="coffee", quote="create a 4 second video", start_photo=1)
    assert result.ok is True, result.text
    [row] = rows(db, user)
    assert (row.start_ref["id"], row.end_ref) == (second, None)
    # The 40x30 start photo's nearest shape, over the pill's 9:16: square on Grok (Veo had none: 16:9).
    assert row.aspect == "1:1"


def test_a_video_starts_on_the_picture_an_image_action_before_it_drew_and_on_none_when_it_drew_none(
    client, db, user, as_user, chat: Chat, dispatched,
):
    """Case B (12-03 live: "draw a cat, then make a video from that picture" started text-to-video): the video's
    start_image names the batch's image action; its frame is the chat photo that action registered (its ledger
    entry's ``photos``); a picture not drawn starts nothing, said."""
    from app.agents.graph.agent_v2.actions import ImageAction, VideoAction
    from app.agents.graph.agent_v2.executor import LEDGER_KEY
    from app.agents.graph.agent_v2.video_adapters import NOT_DRAWN_LINE, check_video
    from app.services.task_redis import clear_task_keys

    image = ImageAction(kind="image", prompt="a cat on a windowsill", quote="draw a cat")
    video = VideoAction(kind="video", prompt="the cat yawns", quote="video", start_image=1)
    sid = chat.seed()
    asked(client, sid, as_user)  # no photo sent: the frame is the drawn one
    state = turn_state(chat, sid)
    # check_video: only an image action before it; a frame named once.
    assert [e for e in check_video(state, 2, video, [image, video]) if e["field"] != "quote"] == []
    for bad, actions in ((2, [image, video]), (1, [video, image]), (3, [image, video])):
        a = video.model_copy(update={"start_image": bad})
        assert "no_such_image" in {e["code"] for e in check_video(state, 2, a, actions)}, bad
    both = video.model_copy(update={"start_photo": 1})
    assert "two_frames" in {e["code"] for e in check_video(state, 2, both, [image, both])}
    end = VideoAction(kind="video", quote="video", end_image=1)
    assert [e for e in check_video(state, 2, end, [image, end]) if e["field"] != "quote"] == []

    # The image action drew photo 1 (the registry's entry as images.chat_turn.finish writes it), the ledger says so.
    drawn = photo(db, user)
    state[registry.REGISTRY_KEY] = [*registry.registry(state), {
        "n": 1, "id": drawn, "url": f"http://media/{drawn}.jpg", "w": 40, "h": 30, "mime": "image/jpeg",
        "r2_key": f"{user.id}/chat/{drawn}.jpg", "expires_at": None, "generated": True}]
    state[LEDGER_KEY] = {"turn": "t", "done": {"1": {"ok": True, "noop": True, "photos": [1]}}}
    result = run(state, prompt="the cat yawns", quote="create a 1 second video", start_image=1)
    assert result.ok is True, result.text
    [row] = rows(db, user)
    assert row.start_ref == {"kind": "chat_photo", "id": drawn} and row.end_ref is None
    clear_task_keys(str(user.id), sid)

    # The picture was refused or failed (nothing registered): no video from the words alone, nothing charged.
    other = chat.seed()
    asked(client, other, as_user)
    state = turn_state(chat, other)
    state[LEDGER_KEY] = {"turn": "t", "done": {"1": {"ok": False, "noop": True, "photos": []}}}
    result = run(state, prompt="the cat yawns", quote="create a 1 second video", start_image=1)
    assert (result.ok, result.code, result.text) == (False, "no_start_photo", NOT_DRAWN_LINE)
    assert len(rows(db, user)) == 1 and offers(state) == []
    clear_task_keys(str(user.id), other)

    # ("Draw the start frame first", then refused again): the photos sent went into the drawn frame,
    # never also into the scene — Grok starts on the drawn photo alone.
    sent = [photo(db, user), photo(db, user)]
    third = chat.seed()
    asked(client, third, as_user, photos=sent)
    state = turn_state(chat, third)
    drawn = photo(db, user)
    state[registry.REGISTRY_KEY] = [*registry.registry(state), {
        "n": 3, "id": drawn, "url": f"http://media/{drawn}.jpg", "w": 40, "h": 30, "mime": "image/jpeg",
        "r2_key": f"{user.id}/chat/{drawn}.jpg", "expires_at": None, "generated": True}]
    from app.agents.graph.agent_v2.apply_tool import turn_id

    # An earlier turn's ledger (this turn's is written only after its first action) draws nothing now: refused.
    state[LEDGER_KEY] = {"turn": "earlier", "done": {"1": {"ok": True, "noop": True, "photos": [3]}}}
    result = run(state, prompt="the gift on the table", quote="create a 1 second video", start_photo=3)
    assert (result.ok, result.code) == (False, "reference_photo_not_supported"), result.text
    state[LEDGER_KEY] = {"turn": turn_id(state, None), "done": {"1": {"ok": True, "noop": True, "photos": [3]}}}
    before = {r.id for r in rows(db, user)}
    result = run(state, prompt="the gift on the table", quote="create a 1 second video", start_image=1)
    assert result.ok is True, result.text
    # The row this run made (one transaction's rows share created_at: no order tells the newest, open suite 12-18).
    [made] = [r for r in rows(db, user) if r.id not in before]
    assert made.start_ref == {"kind": "chat_photo", "id": drawn}


def test_a_video_starts_on_or_shows_the_still_a_frame_action_of_the_batch_took(
    client, db, user, as_user, chat: Chat, dispatched,
):
    """("…"): one message, one
    batch — the frame action (``frame_at``) registers the still as a chat photo, a later video names it by its action
    N: ``start_image`` its start, ``reference_images`` what is in the scene. Only an earlier frame or image action."""
    from app.agents.graph.agent_v2.actions import VideoAction
    from app.agents.graph.agent_v2.apply_tool import turn_id
    from app.agents.graph.agent_v2.executor import LEDGER_KEY
    from app.agents.graph.agent_v2.video_adapters import NOT_DRAWN_LINE, _drawn_now, check_video
    from app.services.task_redis import clear_task_keys

    frame = VideoAction(kind="video", quote="the frame at 2 s", from_video=1, frame_at=2.0)
    starts = VideoAction(kind="video", prompt="she turns", quote="video", start_image=1)
    shows = VideoAction(kind="video", prompt="she walks", quote="video", reference_images=[1])
    remake = VideoAction(kind="video", prompt="x", quote="video", from_video=1)
    sid = chat.seed()
    asked(client, sid, as_user)
    state = turn_state(chat, sid)
    for video in (starts, shows):
        assert [e for e in check_video(state, 2, video, [frame, video]) if e["field"] != "quote"] == []
    for bad, actions in ((1, [remake, shows]), (2, [frame, shows]), (3, [frame, shows])):
        a = shows.model_copy(update={"reference_images": [bad]})
        assert "no_such_image" in {e["code"] for e in check_video(state, 2, a, actions)}, bad

    # The frame took photo 1: the video starts on it (Grok, the pill's default).
    still = photo(db, user)
    state[registry.REGISTRY_KEY] = [*registry.registry(state), {
        "n": 1, "id": still, "url": f"http://media/{still}.png", "w": 40, "h": 30, "mime": "image/png",
        "r2_key": f"{user.id}/chat/{still}.png", "expires_at": None}]
    state[LEDGER_KEY] = {"turn": turn_id(state, None), "done": {"1": {"ok": True, "noop": True, "photos": [1],
                                                                      "kind": "video"}}}
    assert _drawn_now(state) == set()  # a still holds none of this message's photos: they stay in the scene
    before = {r.id for r in rows(db, user)}
    result = run(state, prompt="she turns", quote="create a 1 second video", start_image=1)
    assert result.ok is True, result.text
    [made] = [r for r in rows(db, user) if r.id not in before]
    assert made.start_ref == {"kind": "chat_photo", "id": still}
    clear_task_keys(str(user.id), sid)

    # In the scene, on Seedance: its card to check, the still among its reference photos.
    seedance = {"model": SEEDANCE, "aspect": "9:16", "duration_s": 4, "resolution": "720p"}
    other = chat.seed()
    asked(client, other, as_user, pill=seedance)
    state = turn_state(chat, other)
    state[registry.REGISTRY_KEY] = [*registry.registry(state), {
        "n": 1, "id": still, "url": f"http://media/{still}.png", "w": 40, "h": 30, "mime": "image/png",
        "r2_key": f"{user.id}/chat/{still}.png", "expires_at": None}]
    state[LEDGER_KEY] = {"turn": turn_id(state, None), "done": {"1": {"ok": True, "noop": True, "photos": [1],
                                                                      "kind": "video"}}}
    result = run(state, prompt="she walks", quote="create a 1 second video", reference_images=[1])
    assert result.ok is True, result.text
    [card] = offers(state)
    assert [p["id"] for p in card["video"]["reference_photos"]] == [still] and card["video"]["start_frame"] is None

    # The frame failed (nothing registered): no video, nothing charged.
    state[LEDGER_KEY] = {"turn": turn_id(state, None), "done": {"1": {"ok": False, "noop": True, "photos": []}}}
    result = run(state, prompt="she walks", quote="create a 1 second video", reference_images=[1])
    assert (result.ok, result.code, result.text) == (False, "no_start_photo", NOT_DRAWN_LINE)


def test_the_pills_reference_video_goes_with_a_model_that_follows_one_and_is_said_left_out_otherwise(
    client, db, user, as_user, chat: Chat, dispatched, monkeypatch, r2,
):
    from app.services.videos import jobs
    from tests.integration.services.videos.test_video_skills_references import _video

    ref = {"kind": "library", "id": str(_video(db, r2, user, seconds=3.0).id)}
    sent: list[dict] = []
    real = jobs.request_generation

    def spy(db_, user_, **kwargs):
        sent.append(kwargs)
        return real(db_, user_, **kwargs)

    monkeypatch.setattr(jobs, "request_generation", spy)
    seedance = chat.seed()
    asked(client, seedance, as_user, pill={"model": SEEDANCE, "aspect": "9:16", "duration_s": 4,
                                           "resolution": "720p", "reference_videos": [ref]})
    state = turn_state(chat, seedance)
    assert run(state, prompt="coffee", quote="create a 1 second video").ok is True
    [card] = offers(state)
    assert card["video"]["reference_videos"] == [{**ref, "seconds": 3.0}] and sent == []

    grok = chat.seed()
    asked(client, grok, as_user, pill={**PILL, "reference_videos": [ref]})
    result = run(turn_state(chat, grok), prompt="coffee", quote="create a 1 second video")
    assert result.ok is True and "reference video" in result.text and sent[-1]["reference_videos"] == []


def test_the_agents_video_on_a_board_post_makes_its_shadow_and_names_its_draft(
    client, db, user, as_user, chat: Chat, dispatched,
):
    words = "create a 1 second video for post 1"
    sid = chat.seed([make_session_post(id="p1")])
    asked(client, sid, as_user, message=words)
    state = turn_state(chat, sid, words)
    result = run(state, prompt="a cup of coffee", quote="create a 1 second video", target="1")
    assert result.ok is True, result.text
    [row] = rows(db, user)
    linked = next(p for p in state["posts"] if p["id"] == "p1")["db_post_id"]
    assert row.target == "post" and str(row.post_id) == linked and row.session_id is None
    [card] = offers(state)
    assert card["video"]["post_id"] == linked and card["session_post_id"] == "p1"


# ───: Seedance is offered to check, never started on the ask ──────
#: The card to check's last words, this edition's (``video_offer_card.CONFIRM_LINE``).
PRESS_GENERATE = sold("Nothing is charged until you press", "It starts when you press") + " Generate."
CONFIRM = "The video isn't made yet: check its card and edit the prompt if you like. " + PRESS_GENERATE
WRITTEN = "A cat walks across a desk. No text on screen."  # test_video_chat's writer


# ─── 12-03 live: a confirm-first model's ask is offered; its message never claims a start ──────
LIVE = "A cup of coffee on a wooden table, steam rising, slow push-in, morning light"


def test_the_live_seedance_ask_is_offered_and_its_message_is_codes(
    client, db, user, as_user, chat: Chat, dispatched,
):
    from app.agents.graph.agent_v2.actions import VideoAction
    from app.agents.graph.agent_v2.executor import answered_by_code

    sid = chat.seed()
    asked(client, sid, as_user, message=LIVE,
          pill={"model": SEEDANCE, "aspect": "9:16", "duration_s": 4, "resolution": "720p"})
    state = turn_state(chat, sid, LIVE)
    result = run(state, prompt=LIVE, quote="A cup of coffee")
    assert result.ok is True and result.text == CONFIRM, result.text
    [card] = offers(state)
    v = card["video"]
    assert v["confirm"] is True and "template_id" not in v and (v["model"], v["duration_s"]) == (SEEDANCE, 4)
    assert rows(db, user) == [] and chat.queue["submit"] == []
    # The agent's message is written before code knows whether a video starts, waits or is refused: a batch of
    # videos is answered by their own lines alone.
    assert answered_by_code(VideoAction(kind="video", quote="cup", prompt="coffee"))


# ───: a video in parts — its next step, its series, made at once on their words ──────
NEXT = "Part 1 is on its card: press Generate, then say “part 2”."
PARTS = "make a 30 second ugc video in 2 parts, generate them all without confirmation"


def test_a_part_is_offered_with_its_series_and_the_next_step_said_after_the_code_line(
    client, db, user, as_user, chat: Chat, dispatched,
):
    sid = chat.seed()
    asked(client, sid, as_user, message=PARTS,
          pill={"model": SEEDANCE, "aspect": "9:16", "duration_s": 4, "resolution": "720p"})
    state = turn_state(chat, sid, PARTS)
    result = run(state, prompt="a woman talks to camera", quote="make a 30 second ugc video",
                 part=1, of=2, series="  Morning   routine ", next_step=NEXT)
    assert result.ok is True and result.text == f"{CONFIRM} {NEXT}", result.text
    [card] = offers(state)
    assert card["video"]["series"] == {"title": "Morning routine", "part": 1, "of": 2}
    assert rows(db, user) == [] and chat.queue["submit"] == []
    # A part past its count is no series.
    again = turn_state(chat, sid, PARTS)
    run(again, prompt="a woman talks to camera", quote="make a 30 second ugc video", part=3, of=2)
    assert "series" not in offers(again)[-1]["video"]


def test_start_now_on_their_words_starts_a_confirm_first_part_with_its_written_prompt(
    client, db, user, as_user, chat: Chat, dispatched,
):
    sid = chat.seed()
    asked(client, sid, as_user, message=PARTS,
          pill={"model": SEEDANCE, "aspect": "9:16", "duration_s": 4, "resolution": "720p"})
    state = turn_state(chat, sid, PARTS)
    result = run(state, prompt="a woman talks to camera", quote="make a 30 second ugc video",
                 start_now=True, start_now_quote="generate them all without confirmation",
                 part=1, of=2, series="Morning routine", next_step=NEXT)
    assert result.ok is True and result.text.startswith("Making video") and result.text.endswith(NEXT), result.text
    [row] = rows(db, user)
    assert row.model == SEEDANCE and row.prompt == WRITTEN  # the prompt the card would show, as it is
    [card] = offers(state)
    assert card["video"]["generation"]["id"] == str(row.id) and card["video"]["series"]["part"] == 1


def test_start_now_never_runs_on_an_ai_apps_turn(client, as_user, chat: Chat, dispatched):
    from app.agents.graph.agent_v2.actions import VideoAction
    from app.agents.graph.agent_v2.video_adapters import check_video
    from app.agents.shared.constants import TURN_RECORD_KEY

    sid = chat.seed()
    asked(client, sid, as_user, message=PARTS)
    state = turn_state(chat, sid, PARTS)

    def codes(st, **over):
        action = VideoAction(kind="video", prompt="a woman", start_now=True, **over)
        return {(e["field"], e["code"]) for e in check_video(st, 0, action, [action])}

    assert "start_now" not in {f for f, _ in codes(state)}
    state[TURN_RECORD_KEY] = {"mcp_run": True}
    assert ("start_now", "start_now_not_here") in codes(state)


@pytest.mark.parametrize("settings", [{"duration_s": 4, "resolution": "720p"}, {}], ids=["picked", "model_only"])
def test_the_resolution_picked_on_the_pill_is_not_lowered_by_the_agent(
    client, as_user, chat: Chat, dispatched, settings,
):
    """MEDIA-12: 720p picked, the agent wrote 480p by itself, and the clip was made at 480p with nothing said.
    ``model_only``: a model kept with the account goes alone from a new browser; the pill shows its own 720p."""
    from app.agents.graph.agent_v2.actions import VideoAction
    from app.agents.graph.agent_v2.video_adapters import check_video

    sid = chat.seed()
    asked(client, sid, as_user, message=PARTS, pill={"model": GROK.id, **settings})
    state = turn_state(chat, sid, PARTS)

    def refused(**over):
        action = VideoAction(kind="video", prompt="a cup", **over)
        return [e["code"] for e in check_video(state, 0, action, [action]) if e["field"] == "resolution"]

    assert refused(resolution="480p") == ["resolution_picked"]
    assert refused(resolution="480p", resolution_words="in 480p") == [] == refused(resolution="720p") == refused()


def test_a_later_part_keeps_its_earlier_parts_settings_over_the_pill(client, db, user, as_user, chat: Chat, dispatched):
    sid = chat.seed()
    asked(client, sid, as_user, message=PARTS,
          pill={"model": SEEDANCE, "aspect": "9:16", "duration_s": 4, "resolution": "720p"})
    state = turn_state(chat, sid, PARTS)
    run(state, prompt="part one", quote="make a 30 second ugc video", part=1, of=2, series="Morning routine")
    # "Make part 2" with no model named, the panel now on Grok 1:1: part 2 is made as part 1 was.
    state.update({"_turn_message": "Make part 2 of the morning routine"})
    from app.agents.shared.constants import TURN_VIDEO_DEFAULTS_KEY
    state.pop(TURN_VIDEO_DEFAULTS_KEY, None)  # no model picked on the panel: the earlier part's is the choice
    result = run(state, prompt="part two", quote="Make part 2", part=2, of=2, series="morning routine")
    assert result.ok is True and result.text == CONFIRM, result.text
    state[TURN_VIDEO_DEFAULTS_KEY] = PILL
    run(state, prompt="part two", quote="Make part 2", part=2, of=2, series="morning routine")
    one, two, again = offers(state)
    assert again["video"]["model"] == SEEDANCE and again["video"]["aspect"] == "9:16"
    assert {k: two["video"][k] for k in ("model", "duration_s", "aspect", "resolution")} == {
        k: one["video"][k] for k in ("model", "duration_s", "aspect", "resolution")} == {
        "model": SEEDANCE, "duration_s": 4, "aspect": "9:16", "resolution": "720p"}
    # A video on its own still takes the pill.
    alone = run(state, prompt="a cup", quote="Make part 2")
    assert alone.text.startswith("Making video") and offers(state)[-1]["video"]["model"] == GROK.id
