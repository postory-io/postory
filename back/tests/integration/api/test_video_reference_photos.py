"""A photo the user means as a thing IN the scene — a logo, a product, a character —
goes to a model that takes one as a reference photo (``input_references`` ``image_url``, whole, never cropped),
on every surface; on a model that takes none nothing paid starts unasked and the line offers both ways, priced.

The case: the Postory logo attached (photo 1) and "a cat surfing, the Postory logo on the board". The agent drew a
picture nobody asked for (~7 credits) and animated it. Now: reference_photos [1] → on Seedance its confirm card
carries the logo, no frame, no picture; on Grok Imagine Lite no video, no picture, the line. ``generate`` and the
prompt writer are stubbed (``test_video_chat``'s fixtures); R2 is moto. No model call.
"""

from __future__ import annotations

import base64
import io
import uuid

import pytest
from fastapi import HTTPException

from app.models.video_generation import VideoGeneration
from app.services.videos import generate, pipeline
from app.services.videos.frames import prepare_frame, prepare_reference_photo
from app.services.videos.models import VIDEO_MODELS, catalogue, price_credits
from tests.integration.api.test_video_chat import (  # noqa: F401  (fixtures)
    GROK, Chat, chat, fake_adk, fake_redis, provider, queue, r2, read,
)
from tests.integration.api.test_video_turns import (  # noqa: F401  (fixtures)
    CONFIRM, asked, dispatched, no_skill_router, offers, photo, rows, run, turn_state,
)

pytestmark = pytest.mark.integration

SEEDANCE = "bytedance/seedance-2.5-draft"  # the Seedance that makes 480p
FLASH = VIDEO_MODELS[SEEDANCE]
LOGO_WORDS = "a smiling cat rides a surfboard, the Postory logo on the board"


def _size(data_url: str) -> tuple[int, int]:
    from PIL import Image

    with Image.open(io.BytesIO(base64.b64decode(data_url.split(",", 1)[1]))) as img:
        return img.size


# ─── the catalogue, the request body, the photo as sent ──────────────────────────────────────────────────
def test_only_seedance_takes_reference_photos_and_says_so_in_the_catalogue():
    entries = {m["id"]: m for m in catalogue()["models"]}
    for model_id in ("bytedance/seedance-2.6", "bytedance/seedance-2.5-draft"):
        assert (entries[model_id]["takes_reference_photos"], entries[model_id]["max_reference_photos"]) == (True, 9)
    for model_id in ("x-ai/grok-imagine-video-1.5-lite",):
        assert (entries[model_id]["takes_reference_photos"], entries[model_id]["max_reference_photos"]) == (False, 0)


def test_the_body_sends_photos_before_videos_and_a_model_that_takes_none_never_gets_one():
    body = generate.request_body(FLASH, prompt="p", aspect="9:16", seconds=4, resolution="480p", sound=True,
                                 photos=["data:image/jpeg;base64,AA"], references=["https://r2.example/c.mp4"])
    assert body["input_references"] == [
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AA"}},
        {"type": "video_url", "video_url": {"url": "https://r2.example/c.mp4"}},
    ]
    with pytest.raises(ValueError):
        generate.request_body(GROK, prompt="p", aspect="1:1", seconds=1, resolution="480p", sound=True,
                              photos=["data:image/jpeg;base64,AA"])


def test_a_reference_photo_is_sent_whole_a_frame_cropped():
    from tests.unit.mcp._media_support import encoded

    square = encoded("PNG", (512, 512))
    assert _size(prepare_reference_photo(square)) == (512, 512)  # a square logo stays square
    assert _size(prepare_frame(square, "9:16"))[0] < 512  # a frame takes the clip's shape
    assert max(_size(prepare_reference_photo(encoded("PNG", (3000, 1000))))) == 1280


# ─── the request: refused on a model that takes none, stored and sent on one that does ───────────────────
def test_a_model_that_takes_no_reference_photo_refuses_it_with_the_models_that_do(db, user, chat: Chat):
    sid = chat.seed()
    logo = photo(db, user, session_id=sid)
    with pytest.raises(HTTPException) as refused:
        chat.ask(sid, reference_photos=[{"kind": "chat_photo", "id": logo}])
    assert refused.value.detail == {"code": "reference_photo_not_supported",
                                    "models": ["bytedance/seedance-2.6", "bytedance/seedance-2.5-draft", "alibaba/happywan"]}
    with pytest.raises(HTTPException) as refused:
        chat.ask(sid, model=SEEDANCE, aspect="9:16", duration_s=4,
                 reference_photos=[{"kind": "chat_photo", "id": photo(db, user, session_id=sid)} for _ in range(10)])
    assert refused.value.detail == {"code": "too_many_reference_photos", "max": 9}
    assert rows(db, user) == []


def test_a_seedance_clip_stores_its_reference_photos_at_the_same_price_and_sends_them_whole(
    db, user, chat: Chat, monkeypatch,
):
    sent = []
    monkeypatch.setattr(generate, "submit", lambda body: sent.append(body) or "job-1")
    sid = chat.seed()
    logo = photo(db, user, session_id=sid)
    row = chat.ask(sid, model=SEEDANCE, aspect="9:16", duration_s=4, prompt=LOGO_WORDS,
                   reference_photos=[{"kind": "chat_photo", "id": logo}])
    assert row.reference_photos == [{"kind": "chat_photo", "id": logo}] and row.start_ref is None
    assert row.price_credits == price_credits(FLASH, resolution="480p", aspect="9:16", seconds=4, sound=True)
    chat.submit(row)
    [body] = sent
    [ref] = body["input_references"]
    assert ref["type"] == "image_url" and ref["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert _size(ref["image_url"]["url"]) == (320, 320)  # the 48 px photo whole, enlarged, never cropped to 9:16
    assert "frame_images" not in body


def test_a_reference_photo_gone_before_the_submit_fails_the_clip_and_charges_nothing(db, user, chat: Chat):
    from app.models.chat_attachment import ChatAttachment

    sid = chat.seed()
    logo = photo(db, user, session_id=sid)
    row = chat.ask(sid, model=SEEDANCE, aspect="9:16", duration_s=4, prompt=LOGO_WORDS,
                   reference_photos=[{"kind": "chat_photo", "id": logo}])
    db.get(ChatAttachment, uuid.UUID(logo)).status = "deleted"
    db.commit()
    gid, kwargs = chat.queue["submit"][-1]
    assert pipeline.run_submit(db, row.id, **kwargs) == "failed"
    db.expire_all()
    done = db.get(VideoGeneration, row.id)
    assert (done.status, done.error_code, done.credits_charged) == ("failed", "reference_unavailable", 0)


# ─── the chat agent: a user's case ──────────────────────────────────────────────────────────────────
SEEDANCE_PILL = {"model": SEEDANCE, "aspect": "9:16", "duration_s": 4, "resolution": "480p"}
GROK_PILL = {"model": GROK.id, "aspect": "9:16", "duration_s": 4, "resolution": "720p"}


def test_on_seedance_the_logo_is_the_cards_reference_photo_never_its_frame_and_its_generate_sends_it(
    client, db, user, as_user, chat: Chat, dispatched,
):
    sid = chat.seed()
    logo = photo(db, user)
    asked(client, sid, as_user, message=LOGO_WORDS, pill=SEEDANCE_PILL, photos=[logo])
    state = turn_state(chat, sid, LOGO_WORDS)
    result = run(state, prompt=LOGO_WORDS, quote="a smiling cat rides a surfboard", reference_photos=[1])
    assert result.ok is True and result.text == CONFIRM, result.text
    [card] = offers(state)
    v = card["video"]
    assert v["start_frame"] is None and v["end_frame"] is None  # the logo is no frame
    assert [(p["kind"], p["id"], p["n"]) for p in v["reference_photos"]] == [("chat_photo", logo, 1)]
    assert v["confirm"] is True and v["price_credits"] == price_credits(
        FLASH, resolution="480p", aspect="9:16", seconds=4, sound=True)
    assert rows(db, user) == [] and chat.queue["submit"] == []  # nothing started, nothing drawn

    # The card's Generate, as the front sends it: the reference photos go with it.
    press = client.post("/api/videos/generate", headers=as_user, json={
        **{k: v[k] for k in ("model", "aspect", "duration_s", "resolution", "sound")},
        "prompt": v["sent_prompt"], "prompt_as_is": True,
        "reference_photos": [{"kind": p["kind"], "id": p["id"]} for p in v["reference_photos"]],
        "target": "chat", "session_id": sid, "offer_id": card["offer_id"], "idempotency_key": str(uuid.uuid4())})
    assert press.status_code == 202, press.text
    assert press.json()["reference_photos"] == [{"kind": "chat_photo", "id": logo}]
    [row] = rows(db, user)
    assert row.reference_photos == [{"kind": "chat_photo", "id": logo}] and row.start_ref is None


def test_on_grok_nothing_starts_or_is_drawn_and_the_line_offers_both_ways_with_no_prices(
    client, db, user, as_user, chat: Chat, dispatched,
):
    sid = chat.seed()
    logo = photo(db, user)
    asked(client, sid, as_user, message=LOGO_WORDS, pill=GROK_PILL, photos=[logo])
    state = turn_state(chat, sid, LOGO_WORDS)
    result = run(state, prompt=LOGO_WORDS, quote="a smiling cat rides a surfboard", reference_photos=[1])
    assert (result.ok, result.code) == (False, "reference_photo_not_supported")
    assert result.text == (
        "Grok Imagine Lite can only start a video from a photo, not put one into the scene. I can make it on "
        "HappyWan with Photo 1 as it is, or first draw a frame with it and bring that to life. Pick one "
        "below.")
    assert rows(db, user) == [] and chat.queue["submit"] == []
    [card] = offers(state)  # its two buttons; nothing started
    assert card["video"]["generation"]["error_code"] == "reference_photo_not_supported"
    assert [p["id"] for p in card["video"]["reference_photos"]] == [logo] and card["video"]["start_frame"] is None


def test_a_reference_photo_must_be_a_live_photo_and_never_also_a_frame(client, db, user, as_user, chat: Chat,
                                                                       dispatched):
    from app.agents.graph.agent_v2.actions import VideoAction
    from app.agents.graph.agent_v2.video_adapters import check_video

    sid = chat.seed()
    asked(client, sid, as_user, message=LOGO_WORDS, pill=SEEDANCE_PILL, photos=[photo(db, user)])
    state = turn_state(chat, sid, LOGO_WORDS)
    codes = lambda **kw: {e["code"] for e in check_video(state, 1, VideoAction(kind="video", quote="x", **kw), [])  # noqa: E731
                          if e["field"] != "quote"}
    assert "no_such_photo" in codes(reference_photos=[7])
    assert "photo_twice" in codes(reference_photos=[1], start_photo=1)
    assert codes(reference_photos=[1]) == set()

    # A gone photo starts nothing: the video is not made without what they asked to be in it.
    result = run(state, prompt=LOGO_WORDS, quote="a smiling cat rides a surfboard", reference_photos=[1, 7])
    assert (result.ok, result.code) == (False, "reference_unavailable") and "didn't start" in result.text
    assert offers(state) == []
