"""(decision 6 → Video): an ``@element`` a video's words name brings its photos, frozen
where the user sees the clip — the chat's confirm card (who is who on it, its Generate sends exactly that set),
the Generate video window's quote (``POST /api/videos/quote``). ``generate`` and the prompt writer are stubbed
(``test_video_chat``'s fixtures); R2 is moto. No model call.
"""

from __future__ import annotations

import uuid

import pytest

from app.models.element import Element
from app.models.video_generation import VideoGeneration
from tests.integration.api.test_video_chat import (  # noqa: F401  (fixtures)
    Chat, chat, fake_adk, fake_redis, provider, queue, r2, read,
)
from tests.integration.api.test_video_turns import (  # noqa: F401  (fixtures)
    asked, dispatched, no_skill_router, offers, run, turn_state,
)
from tests.factories import make_credit_purchase
from tests.integration.services.videos.test_video_skills_references import _video

pytestmark = pytest.mark.integration

FAST = "bytedance/seedance-2.6"
PILL = {"model": FAST, "aspect": "9:16", "duration_s": 4, "resolution": "720p"}


def _mascot(db, r2, user) -> tuple[Element, object]:
    picture = _video(db, r2, user, media_type="image")
    item = Element(user_id=user.id, name="Mo", slug="mo", category="character", text="a round blue mascot",
                   asset_ids=[str(picture.id)], order=0)
    db.add(item)
    db.commit()
    return item, picture


def test_the_confirm_card_carries_the_elements_photo_and_its_generate_sends_that_set(
    client, db, user, as_user, chat: Chat, dispatched, r2,
):
    _item, picture = _mascot(db, r2, user)
    sid = chat.seed()
    asked(client, sid, as_user, message="@mo waves at the camera", pill=PILL)
    state = turn_state(chat, sid, "@mo waves at the camera")
    result = run(state, prompt="@mo waves at the camera", quote="@mo waves at the camera")
    assert result.ok is True, result.text
    [card] = offers(state)
    video = card["video"]
    assert len(video["reference_photos"]) == 1 and video["start_frame"] is None
    assert video["element_map"] == [{"slug": "mo", "name": "Mo", "category": "character", "photos": [1], "videos": []}]
    assert video["left_out"] == []

    # Its Generate: the card's prompt as it is, with the card's set — the row takes exactly it.
    pressed = client.post("/api/videos/generate", headers=as_user, json={
        "model": FAST, "prompt": video["sent_prompt"], "prompt_as_is": True, "aspect": "9:16", "duration_s": 4,
        "resolution": "720p", "target": "chat", "session_id": sid, "offer_id": card["offer_id"],
        "reference_photos": [{"kind": r["kind"], "id": r["id"]} for r in video["reference_photos"]],
    })
    assert pressed.status_code == 202, pressed.text
    row = db.get(VideoGeneration, uuid.UUID(pressed.json()["id"]))
    assert [r["id"] for r in row.reference_photos] == [r["id"] for r in video["reference_photos"]]
    assert picture is not None


def test_the_card_names_the_turns_element_when_the_agents_words_carry_no_slug(
    client, db, user, as_user, chat: Chat, dispatched, r2,
):
    """The chat puts an ``@element``'s photo in as the message's own and the agent writes its words, not the slug
    (a real turn): the card's map is the turn's elements', so it still says who photo 1 is."""
    _mascot(db, r2, user)
    sid = chat.seed()
    asked(client, sid, as_user, message="@mo waves at the camera", pill=PILL)
    state = turn_state(chat, sid, "@mo waves at the camera")
    result = run(state, prompt="a round blue mascot waves at the camera", quote="@mo waves at the camera")
    assert result.ok is True, result.text
    [card] = offers(state)
    video = card["video"]
    assert len(video["reference_photos"]) == 1
    assert video["element_map"] == [{"slug": "mo", "name": "Mo", "category": "character", "photos": [1], "videos": []}]


def test_the_window_quote_shows_the_set_and_the_generate_sends_it_as_it_is(client, db, user, as_user, r2, provider):
    make_credit_purchase(db, user, credits=200)
    _item, picture = _mascot(db, r2, user)
    body = {"model": FAST, "prompt": "@mo waves", "aspect": "9:16", "duration_s": 4, "resolution": "720p"}
    quoted = client.post("/api/videos/quote", headers=as_user, json=body)
    assert quoted.status_code == 200, quoted.text
    answer = quoted.json()
    assert answer["reference_photos"] == [{"kind": "library", "id": str(picture.id), "url": picture.public_url}]
    assert answer["element_map"][0]["photos"] == [1] and answer["max_reference_photos"] == 9
    assert answer["left_out"] == []
    started = client.post("/api/videos/generate", headers=as_user, json={
        **body, "reference_photos": [{"kind": "library", "id": str(picture.id)}], "element_references": False,
        "idempotency_key": str(uuid.uuid4())})
    assert started.status_code == 202, started.text
    assert [r["id"] for r in started.json()["reference_photos"]] == [str(picture.id)]

    # A model that takes no photo: only the words go, and why is said by its fields.
    grok = client.post("/api/videos/quote", headers=as_user,
                       json={**body, "model": "x-ai/grok-imagine-video-1.5-lite", "duration_s": 4, "resolution": "720p"})
    assert grok.status_code == 200, grok.text
    assert grok.json()["reference_photos"] == [] and grok.json()["left_out"] == [
        {"slug": "mo", "name": "Mo", "kind": "photo", "count": 1, "reason": "model"}]


def _voice(db, user) -> tuple[Element, object]:
    """A voice Element — one 6 s MP3 sample in the library."""
    from app.models.media_asset import MediaAsset

    asset_id = uuid.uuid4()
    sample = MediaAsset(id=asset_id, user_id=user.id, r2_key=f"{user.id}/library/{asset_id}.mp3",
                        public_url=f"http://media/{asset_id}.mp3", media_type="audio", mime_type="audio/mpeg",
                        file_size=4, file_name="mo-voice.mp3", status="uploaded", duration_seconds=6.0)
    db.add(sample)
    item = Element(user_id=user.id, name="Mo voice", slug="mo-voice", category="voice", text="warm, low",
                   asset_ids=[str(asset_id)], order=1)
    db.add(item)
    db.commit()
    return item, sample


def test_a_voice_named_beside_its_character_goes_as_the_clips_reference_audio(
    client, db, user, as_user, chat: Chat, dispatched, r2, provider,
):
    """``@mo-voice`` beside ``@mo`` sends its sample as reference audio on Seedance —
    in the window's quote, its Generate and the chat's confirm card; a model that takes no audio says so."""
    make_credit_purchase(db, user, credits=200)
    _item, picture = _mascot(db, r2, user)
    _voice_item, sample = _voice(db, user)
    words = "@mo says hi in the voice of @mo-voice"
    body = {"model": FAST, "prompt": words, "aspect": "9:16", "duration_s": 4, "resolution": "720p"}
    quoted = client.post("/api/videos/quote", headers=as_user, json=body)
    assert quoted.status_code == 200, quoted.text
    answer = quoted.json()
    assert [a["id"] for a in answer["reference_audios"]] == [str(sample.id)]
    assert answer["reference_audios"][0]["seconds"] == 6.0
    assert {e["slug"]: e.get("audios", []) for e in answer["element_map"]} == {"mo": [], "mo-voice": [1]}
    assert answer["left_out"] == []
    started = client.post("/api/videos/generate", headers=as_user, json={
        **body, "reference_photos": [{"kind": "library", "id": str(picture.id)}],
        "reference_audios": [{"kind": "library", "id": str(sample.id)}], "element_references": False,
        "idempotency_key": str(uuid.uuid4())})
    assert started.status_code == 202, started.text
    assert [a["id"] for a in started.json()["reference_audios"]] == [str(sample.id)]

    # A model that takes no audio: the voice is left out and said so.
    grok = client.post("/api/videos/quote", headers=as_user,
                       json={**body, "model": "x-ai/grok-imagine-video-1.5-lite", "resolution": "720p"})
    assert grok.status_code == 200, grok.text
    assert grok.json()["reference_audios"] == []
    assert {"slug": "mo-voice", "name": "Mo voice", "kind": "audio", "count": 1, "reason": "model"} in \
        grok.json()["left_out"]

    # The chat's confirm card freezes the same set.
    sid = chat.seed()
    asked(client, sid, as_user, message=words, pill=PILL)
    state = turn_state(chat, sid, words)
    result = run(state, prompt=words, quote=words)
    assert result.ok is True, result.text
    [card] = offers(state)
    assert [a["id"] for a in card["video"]["reference_audios"]] == [str(sample.id)]
    assert len(card["video"]["reference_photos"]) == 1


def test_the_writer_is_told_which_reference_audio_is_whose_voice(db, user, r2):
    """The prompt writer's who-is-who names the voice's sample (a real 12-09 clip spoke in another
    voice when the writer knew only "a reference audio")."""
    from app.services.videos import pipeline, references as video_refs
    from app.services.videos.element_refs import describe

    _item, picture = _mascot(db, r2, user)
    _voice_item, sample = _voice(db, user)
    mapping = pipeline._element_map(db, user.id, "@mo says hi in the voice of @mo-voice", [],
                                    [{"kind": "library", "id": str(picture.id)}], [],
                                    video_refs.stored([{"kind": "library", "id": str(sample.id)}]))
    assert {e["slug"]: e.get("audios") for e in mapping} == {"mo": None, "mo-voice": [1]}
    assert any(line.startswith("reference audio 1: Mo voice — the voice") for line in describe(mapping))


def test_a_named_voice_shows_on_the_message_as_its_audio_and_goes_to_the_clip_once(
    client, db, user, as_user, chat: Chat, dispatched, r2, provider,
):
    """("…"): a voice the message names is its
    audio file, numbered like its photos; the card takes the sample once — whether the agent names that audio or not."""
    from app.services.chat_attachments import registry

    make_credit_purchase(db, user, credits=200)
    _item, picture = _mascot(db, r2, user)
    _voice_item, sample = _voice(db, user)
    words = "@mo says hi in the voice of @mo-voice"
    sid = chat.seed()
    asked(client, sid, as_user, message=words, pill=PILL)
    state = turn_state(chat, sid, words)
    entries = {str(e["id"]): e for e in registry.registry(state)}
    shown = [entries[i] for i in registry.meta_shown_ids(registry.turn_meta(state))]
    [audio] = [e for e in shown if registry.kind(e) == registry.AUDIO]  # (the test's picture is no real image)
    assert audio["brand"]["slug"] == "mo-voice"

    for named in ([], [str(audio["n"])]):
        result = run(state, prompt=words, quote=words, audio=named)
        assert result.ok is True, result.text
        card = offers(state)[-1]["video"]
        assert len(card["reference_audios"]) == 1, card["reference_audios"]
        assert {e["slug"]: e.get("audios", []) for e in card["element_map"]}["mo-voice"] == [1]
