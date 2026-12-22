"""A library audio the clip moves to — a beat, a voice — on a Seedance model, beside a
reference photo or video, on every surface; refused before anything is paid on a model that takes none (Grok),
beside a frame, past its limits or not MP3 / WAV. Alone — no photo or video beside it — every Seedance model
takes it (2.0 Fast, which refused it, is retired).

The request: stored with its seconds and file name, priced as none, sent as a presigned HTTPS ``audio_url``. The chat:
the Video pill's audio (``video_defaults.reference_audios``) with the message's photo — the photo goes into the scene,
never a frame — makes the confirm card carry both; on Grok nothing starts, the line names the model that takes it.
``generate`` and the prompt writer are stubbed (``test_video_chat``'s fixtures); R2 is moto. No model call.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

from app.models.media_asset import MediaAsset
from app.models.video_generation import VideoGeneration
from app.services import r2_storage
from app.services.videos import generate, pipeline
from app.services.videos.models import VIDEO_MODELS, price_credits
from tests.integration.api.test_video_chat import (  # noqa: F401  (fixtures)
    GROK, Chat, chat, fake_adk, fake_redis, provider, queue, r2, read,
)
from tests.integration.api.test_video_turns import (  # noqa: F401  (fixtures)
    CONFIRM, asked, dispatched, no_skill_router, offers, photo, rows, run, turn_state,
)

pytestmark = pytest.mark.integration

SEEDANCE = "bytedance/seedance-2.5-draft"  # the Seedance that makes 480p
FLASH = VIDEO_MODELS[SEEDANCE]
WORDS = "the cat in the photo dances on a rooftop to the beat"
SEEDANCE_PILL = {"model": SEEDANCE, "aspect": "9:16", "duration_s": 4, "resolution": "480p"}
GROK_PILL = {"model": GROK.id, "aspect": "9:16", "duration_s": 4, "resolution": "720p"}


def audio(db, user, seconds=6.0, *, mime="audio/mpeg", name="beat.mp3") -> str:
    """A library audio file of ``user``, its bytes in (fake) R2."""
    asset_id = uuid.uuid4()
    key = f"{user.id}/library/{asset_id}.mp3"
    r2_storage.upload_bytes(key, b"ID3audio", mime)
    db.add(MediaAsset(id=asset_id, user_id=user.id, r2_key=key, public_url=f"http://media/{key}", media_type="audio",
                      mime_type=mime, file_size=8, file_name=name, status="uploaded", duration_seconds=seconds))
    db.commit()
    return str(asset_id)


def _https(monkeypatch) -> list:
    urls = []

    def presign(key, expires_in=3600):
        urls.append(key)
        return f"https://r2.example/{key}?sig=1"

    monkeypatch.setattr(r2_storage, "generate_presigned_get_url", presign)
    return urls


def lib(asset_id: str) -> dict:
    return {"kind": "library", "id": asset_id}


# ─── the request ─────────────────────────────────────────────────────────────────────────────────────────
def test_every_refusal_comes_before_anything_is_stored_or_paid(db, user, chat: Chat):
    from tests.factories import make_user

    sid = chat.seed()
    beat = audio(db, user)
    seedance = dict(model=SEEDANCE, aspect="9:16", duration_s=4)

    def refused(**over) -> dict:
        with pytest.raises(HTTPException) as exc:
            chat.ask(sid, **over)
        db.rollback()
        return exc.value.detail

    logo = {"kind": "chat_photo", "id": photo(db, user, session_id=sid)}
    assert refused(reference_audios=[lib(beat)], prompt=WORDS) == {
        "code": "reference_audio_not_supported",
        "models": ["bytedance/seedance-2.6", "bytedance/seedance-2.5-draft",
                   "alibaba/happywan"]}
    assert refused(**seedance, start_ref=logo, reference_audios=[lib(beat)]) == {"code": "frame_with_references"}
    assert refused(**seedance, reference_photos=[logo], reference_audios=[lib(audio(db, user, 1.0))]) == {
        "code": "reference_audio_length", "min": 2, "max": 15}
    assert refused(**seedance, reference_photos=[logo],
                   reference_audios=[lib(audio(db, user, 8.0)), lib(audio(db, user, 8.0))])["code"] \
        == "reference_audio_length"
    assert refused(**seedance, reference_photos=[logo],
                   reference_audios=[lib(audio(db, user, 3.0)) for _ in range(4)]) == {
        "code": "too_many_reference_audios", "max": 3}
    assert refused(**seedance, reference_photos=[logo],
                   reference_audios=[lib(audio(db, user, mime="audio/mp4", name="v.m4a"))]) == {
        "code": "reference_audio_format"}
    assert refused(**seedance, reference_photos=[logo], reference_audios=[{"kind": "chat_photo", "id": logo["id"]}]) \
        == {"code": "reference_unavailable"}  # a chat holds no audio
    assert refused(**seedance, reference_photos=[logo], reference_audios=[lib(audio(db, make_user(db)))]) == {
        "code": "reference_unavailable"}
    assert rows(db, user) == [] and chat.queue["submit"] == []


def test_a_photo_as_reference_audio_is_no_audio(db, user, chat: Chat):
    sid = chat.seed()
    picture = MediaAsset(id=uuid.uuid4(), user_id=user.id, r2_key="p.png", public_url="http://media/p.png",
                         media_type="image", mime_type="image/png", file_size=4, file_name="p.png", status="uploaded")
    db.add(picture)
    db.commit()
    with pytest.raises(HTTPException) as exc:
        chat.ask(sid, model=SEEDANCE, aspect="9:16", duration_s=4, prompt=WORDS,
                 reference_photos=[{"kind": "chat_photo", "id": photo(db, user, session_id=sid)}],
                 reference_audios=[lib(str(picture.id))])
    assert exc.value.detail == {"code": "reference_not_audio"}


def test_a_seedance_clip_stores_its_audio_at_the_same_price_and_sends_a_presigned_https_url(
    db, user, chat: Chat, monkeypatch,
):
    sent, written = [], []
    monkeypatch.setattr(generate, "submit", lambda body: sent.append(body) or "job-1")
    from app.services.videos import prompt_writer

    monkeypatch.setattr(prompt_writer, "write",
                        lambda *a, **k: written.append(k) or prompt_writer.Written("A cat dances to the beat.", None))
    urls = _https(monkeypatch)
    sid = chat.seed()
    logo = photo(db, user, session_id=sid)
    beat = audio(db, user, 6.0)
    row = chat.ask(sid, model=SEEDANCE, aspect="9:16", duration_s=4, prompt=WORDS,
                   reference_photos=[{"kind": "chat_photo", "id": logo}], reference_audios=[lib(beat)])
    assert row.reference_audios == [{"kind": "library", "id": beat, "seconds": 6.0, "name": "beat.mp3"}]
    assert row.start_ref is None
    assert row.price_credits == price_credits(FLASH, resolution="480p", aspect="9:16", seconds=4, sound=True)
    chat.submit(row)
    [body] = sent
    key = db.get(MediaAsset, uuid.UUID(beat)).r2_key
    assert urls == [key]
    assert body["input_references"][-1] == {"type": "audio_url", "audio_url": {"url": f"https://r2.example/{key}?sig=1"}}
    assert [r["type"] for r in body["input_references"]] == ["image_url", "audio_url"]
    assert written[0]["audios"] == 1 and written[0]["photos"] == 1


def test_storage_without_https_sends_the_audio_through_fals_storage(db, user, chat: Chat, monkeypatch):
    """A local stack's MinIO answers http://, out of the provider's reach: the audio goes on fal's storage."""
    from app.services.videos import fal

    sent = []
    monkeypatch.setattr(generate, "submit", lambda body: sent.append(body) or "job-1")
    from app.services.videos import prompt_writer

    monkeypatch.setattr(prompt_writer, "write", lambda *a, **k: prompt_writer.Written("A cat dances to the beat.", None))
    monkeypatch.setattr(r2_storage, "generate_presigned_get_url", lambda key, expires_in=3600: f"http://minio/{key}")
    monkeypatch.setattr(r2_storage, "download_fileobj", lambda key, fh: fh.write(b"ID3"))
    put = []
    monkeypatch.setattr(fal, "upload", lambda path, mime="video/mp4": put.append(mime) or "https://fal.example/a.mp3")
    sid = chat.seed()
    row = chat.ask(sid, model=SEEDANCE, aspect="9:16", duration_s=4, prompt=WORDS,
                   reference_photos=[{"kind": "chat_photo", "id": photo(db, user, session_id=sid)}],
                   reference_audios=[lib(audio(db, user))])
    gid, kwargs = chat.queue["submit"][-1]
    pipeline.run_submit(db, row.id, **kwargs)
    [body] = sent
    assert put == ["audio/mpeg"]
    assert body["input_references"][-1] == {"type": "audio_url", "audio_url": {"url": "https://fal.example/a.mp3"}}


def test_an_audio_gone_fails_the_clip_and_charges_nothing(db, user, chat: Chat, monkeypatch):
    sid = chat.seed()
    logo = {"kind": "chat_photo", "id": photo(db, user, session_id=sid)}
    ask = dict(model=SEEDANCE, aspect="9:16", duration_s=4, prompt=WORDS, reference_photos=[logo])
    _https(monkeypatch)
    beat = audio(db, user)
    gone = chat.ask(sid, **ask, reference_audios=[lib(beat)])
    db.get(MediaAsset, uuid.UUID(beat)).deleted_at = datetime.now(timezone.utc)
    db.commit()
    gid, kwargs = chat.queue["submit"][-1]
    assert pipeline.run_submit(db, gone.id, **kwargs) == "failed"
    db.expire_all()
    done = db.get(VideoGeneration, gone.id)
    assert (done.status, done.error_code, done.credits_charged) == ("failed", "reference_unavailable", 0)


def test_the_generation_answers_its_audio_and_the_library_edit_names_it(client, db, user, as_user, chat: Chat):
    from app.services import media_ai_inputs

    sid = chat.seed()
    beat = audio(db, user, 6.0)
    row = chat.ask(sid, model=SEEDANCE, aspect="9:16", duration_s=4, prompt=WORDS,
                   reference_photos=[{"kind": "chat_photo", "id": photo(db, user, session_id=sid)}],
                   reference_audios=[lib(beat)])
    got = client.get(f"/api/videos/generations/{row.id}", headers=as_user)
    assert got.status_code == 200 and got.json()["reference_audios"] == [
        {"kind": "library", "id": beat, "seconds": 6.0, "name": "beat.mp3"}]
    made = MediaAsset(id=uuid.uuid4(), user_id=user.id, r2_key="k.mp4", public_url="http://media/k.mp4",
                      media_type="video", mime_type="video/mp4", file_size=4, file_name="v.mp4", status="uploaded",
                      duration_seconds=4.0)
    db.add(made)
    db.get(VideoGeneration, row.id).asset_id = made.id
    db.commit()
    inputs = media_ai_inputs.ai_detail(db, user.id, made.id)["inputs"]
    [sound] = [i for i in inputs if i["role"] == "reference_audio"]
    assert (sound["kind"], str(sound["id"]), sound["media_type"], sound["seconds"], sound["name"], sound["available"]) \
        == ("library", beat, "audio", 6.0, "beat.mp3", True)


def test_the_web_route_takes_reference_audios(client, db, user, as_user, chat: Chat):
    sid = chat.seed()
    beat = audio(db, user)
    logo = photo(db, user, session_id=sid)
    sent = client.post("/api/videos/generate", headers=as_user, json={
        "model": SEEDANCE, "prompt": WORDS, "aspect": "9:16", "duration_s": 4, "resolution": "480p", "sound": True,
        "reference_photos": [{"kind": "chat_photo", "id": logo}], "reference_audios": [lib(beat)],
        "target": "chat", "session_id": sid, "idempotency_key": str(uuid.uuid4())})
    assert sent.status_code == 202, sent.text
    assert [a["id"] for a in sent.json()["reference_audios"]] == [beat]
    grok = client.post("/api/videos/generate", headers=as_user, json={
        "model": GROK.id, "prompt": WORDS, "aspect": "9:16", "duration_s": 4, "resolution": "720p", "sound": True,
        "reference_audios": [lib(beat)], "target": "chat", "session_id": sid, "idempotency_key": str(uuid.uuid4())})
    assert grok.status_code == 422 and grok.json()["detail"]["code"] == "reference_audio_not_supported"
    assert len(rows(db, user)) == 1


# ─── the chat agent ──────────────────────────────────────────────────────────────────────────────────────
def test_the_pills_audio_with_the_messages_photo_makes_a_card_with_both_and_no_frame(
    client, db, user, as_user, chat: Chat, dispatched,
):
    sid = chat.seed()
    cat = photo(db, user)
    beat = audio(db, user, 6.0)
    asked(client, sid, as_user, message=WORDS, pill={**SEEDANCE_PILL, "reference_audios": [lib(beat)]}, photos=[cat])
    state = turn_state(chat, sid, WORDS)
    result = run(state, prompt=WORDS, quote="the cat dances")
    assert result.ok is True and result.text == CONFIRM, result.text
    [card] = offers(state)
    v = card["video"]
    assert v["start_frame"] is None and v["end_frame"] is None  # the photo is what is in the scene
    assert [(p["kind"], p["id"]) for p in v["reference_photos"]] == [("chat_photo", cat)]
    assert v["reference_audios"] == [{"kind": "library", "id": beat, "seconds": 6.0, "name": "beat.mp3"}]
    assert v["price_credits"] == price_credits(FLASH, resolution="480p", aspect="9:16", seconds=4, sound=True)
    assert rows(db, user) == [] and chat.queue["submit"] == []  # nothing started before its Generate

    press = client.post("/api/videos/generate", headers=as_user, json={
        **{k: v[k] for k in ("model", "aspect", "duration_s", "resolution", "sound")},
        "prompt": v["sent_prompt"], "prompt_as_is": True,
        "reference_photos": [{"kind": p["kind"], "id": p["id"]} for p in v["reference_photos"]],
        "reference_audios": [{"kind": a["kind"], "id": a["id"]} for a in v["reference_audios"]],
        "target": "chat", "session_id": sid, "offer_id": card["offer_id"], "idempotency_key": str(uuid.uuid4())})
    assert press.status_code == 202, press.text
    [row] = rows(db, user)
    assert [a["id"] for a in row.reference_audios] == [beat]


def test_audio_alone_in_the_chat_makes_a_card_to_check(client, db, user, as_user, chat: Chat, dispatched):
    # Every Seedance model takes audio with no photo or video beside it (2.0 Fast refused it).
    sid = chat.seed()
    beat = audio(db, user)
    pill = {**SEEDANCE_PILL, "reference_audios": [lib(beat)]}
    asked(client, sid, as_user, message=WORDS, pill=pill)
    state = turn_state(chat, sid, WORDS)
    result = run(state, prompt=WORDS, quote="the cat dances")
    assert result.ok is True and result.text == CONFIRM, result.text
    [card] = offers(state)
    assert [a["id"] for a in card["video"]["reference_audios"]] == [beat] and card["video"]["reference_photos"] == []
    assert rows(db, user) == [] and chat.queue["submit"] == []


def test_on_grok_the_audio_is_never_dropped_nothing_starts_and_the_line_names_happywan(
    client, db, user, as_user, chat: Chat, dispatched,
):
    sid = chat.seed()
    beat = audio(db, user)
    asked(client, sid, as_user, message=WORDS, pill={**GROK_PILL, "reference_audios": [lib(beat)]},
          photos=[photo(db, user)])
    state = turn_state(chat, sid, WORDS)
    result = run(state, prompt=WORDS, quote="the cat dances")
    assert (result.ok, result.code) == (False, "reference_audio_not_supported")
    assert result.text == ("Grok Imagine Lite can't follow audio, so I didn't start it. I can make it on HappyWan "
                           "with your audio, or on Grok Imagine Lite without it. Which would you like?")
    assert rows(db, user) == [] and offers(state) == [] and chat.queue["submit"] == []


def test_a_start_photo_asked_with_audio_starts_nothing_and_offers_both_ways(client, db, user, as_user, chat: Chat,
                                                                           dispatched):
    sid = chat.seed()
    beat = audio(db, user)
    asked(client, sid, as_user, message=WORDS, pill={**SEEDANCE_PILL, "reference_audios": [lib(beat)]},
          photos=[photo(db, user)])
    state = turn_state(chat, sid, WORDS)
    result = run(state, prompt=WORDS, quote="the cat dances", start_photo=1)
    assert (result.ok, result.code) == (False, "frame_with_references")
    assert "follow audio" in result.text and offers(state) == []


def test_the_agent_names_a_library_audio_by_its_id(client, db, user, as_user, chat: Chat, dispatched):
    sid = chat.seed()
    cat = photo(db, user)
    beat = audio(db, user, 6.0)
    asked(client, sid, as_user, message=WORDS, pill=SEEDANCE_PILL, photos=[cat])
    state = turn_state(chat, sid, WORDS)
    result = run(state, prompt=WORDS, quote="the cat dances", audio=[beat])
    assert result.ok is True, result.text
    [card] = offers(state)
    assert [a["id"] for a in card["video"]["reference_audios"]] == [beat]
    assert card["video"]["start_frame"] is None
