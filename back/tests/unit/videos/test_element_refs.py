"""``videos.element_refs`` (decision 6 → Video): the reference set an AI video takes
from the user's Elements — the user's own files first, then the elements' by their ``@`` order, then those a skill
names; the model's limits; nothing beside a frame; only the text on a model that takes none, said; who is who for
the prompt writer. DB only, no model call.
"""

from __future__ import annotations

import uuid

import pytest

from app.models.element import Element
from app.models.media_asset import MediaAsset
from app.services.images import references as image_refs
from app.services.videos import element_refs, prompt_writer
from app.services.videos import references as video_refs
from app.services.videos.models import FIRST_FRAME, VIDEO_MODELS
from tests.factories import make_user

pytestmark = pytest.mark.db

SEEDANCE = VIDEO_MODELS["bytedance/seedance-2.6"]
GROK = VIDEO_MODELS["x-ai/grok-imagine-video-1.5-lite"]


def _asset(db, user, *, video=False, seconds=3.0) -> MediaAsset:
    asset_id = uuid.uuid4()
    ext, mime = ("mp4", "video/mp4") if video else ("png", "image/png")
    asset = MediaAsset(id=asset_id, user_id=user.id, r2_key=f"{user.id}/library/{asset_id}.{ext}",
                       public_url=f"http://media/{asset_id}.{ext}", media_type="video" if video else "image",
                       mime_type=mime, file_size=4, file_name=f"f.{ext}", status="uploaded",
                       width=None if video else 512, height=None if video else 512,
                       duration_seconds=seconds if video else None)
    db.add(asset)
    db.commit()
    return asset


def _element(db, user, slug, category, files) -> Element:
    item = Element(user_id=user.id, name=slug.title(), slug=slug, category=category, text="",
                   asset_ids=[str(f.id) for f in files], order=0)
    db.add(item)
    db.commit()
    return item


def test_own_files_first_then_elements_by_their_order_each_named(db):
    user = make_user(db)
    own = _asset(db, user)
    anna_1, anna_2, cafe, clip = _asset(db, user), _asset(db, user), _asset(db, user), _asset(db, user, video=True)
    _element(db, user, "anna", "character", [anna_1, anna_2, clip])
    _element(db, user, "cafe", "location", [cafe])
    found = element_refs.resolve(db, user, SEEDANCE, "@cafe at dawn, @anna walks in", (), (),
                                 ([image_refs.Reference(image_refs.LIBRARY, own.id)], []))
    assert [p.id for p in found.photos] == [own.id, cafe.id, anna_1.id, anna_2.id]
    assert [c.id for c in found.clips] == [clip.id]
    assert found.mapping == [
        {"slug": "cafe", "name": "Cafe", "category": "location", "photos": [2], "videos": []},
        {"slug": "anna", "name": "Anna", "category": "character", "photos": [3, 4], "videos": [1]},
    ]
    assert found.left_out == []
    # The writer's map: each by its name and role; the user's own photo said as theirs.
    block = prompt_writer._references_map_block(len(found.photos), found.mapping)
    assert "- photo 2: Cafe — the location" in block
    assert "- photos 3–4 and reference video 1: Anna — the character" in block
    assert "- photo 1: the user's own" in block


def test_a_picked_photo_that_is_an_elements_file_goes_once(db):
    user = make_user(db)
    logo = _asset(db, user)
    _element(db, user, "acme", "brand", [logo])
    found = element_refs.resolve(db, user, SEEDANCE, "an ad in @acme style", (), (),
                                 ([image_refs.Reference(image_refs.LIBRARY, logo.id)], []))
    assert [p.id for p in found.photos] == [logo.id]
    assert found.mapping[0]["photos"] == [1]


def test_past_the_models_limit_the_rest_is_left_out_and_said(db):
    user = make_user(db)
    files = [_asset(db, user) for _ in range(SEEDANCE.max_reference_photos + 2)]
    _element(db, user, "crowd", "character", files)
    found = element_refs.resolve(db, user, SEEDANCE, "@crowd dances")
    assert len(found.photos) == SEEDANCE.max_reference_photos
    assert found.left_out == [{"slug": "crowd", "name": "Crowd", "kind": "photo", "count": 2, "reason": "limit"}]
    assert element_refs.notes(found.left_out, SEEDANCE) == [
        f"{SEEDANCE.label} takes at most {SEEDANCE.max_reference_photos} reference photos, so 2 of @crowd's photos "
        "are left out."]


def test_beside_a_frame_no_element_file_goes(db):
    user = make_user(db)
    photo, clip = _asset(db, user), _asset(db, user, video=True)
    _element(db, user, "anna", "character", [photo, clip])
    found = element_refs.resolve(db, user, SEEDANCE, "@anna waves", (), (FIRST_FRAME,))
    assert found.photos == [] and found.clips == [] and found.mapping == []
    assert {(e["kind"], e["reason"]) for e in found.left_out} == {("photo", "frame"), ("video", "frame")}
    assert element_refs.notes(found.left_out, SEEDANCE, (FIRST_FRAME,))[0].startswith(
        "It starts on a photo, so @anna's photos are left out")


def test_a_model_without_references_gets_only_the_text_and_names_the_one_that_does(db):
    user = make_user(db)
    _element(db, user, "anna", "character", [_asset(db, user)])
    found = element_refs.resolve(db, user, GROK, "@anna waves")
    assert found.photos == [] and found.left_out[0]["reason"] == "model"
    assert element_refs.notes(found.left_out, GROK) == ["Grok Imagine Lite doesn't take @anna's photos — Seedance or HappyWan does."]


def test_an_element_a_skill_names_brings_its_files_after_the_words(db):
    user = make_user(db)
    mug, logo = _asset(db, user), _asset(db, user)
    _element(db, user, "mug", "prop", [mug])
    brand = _element(db, user, "acme", "brand", [logo])
    found = element_refs.resolve(db, user, SEEDANCE, "@mug on a table", [{"id": "s", "elements": [str(brand.id)]}])
    assert [p.id for p in found.photos] == [mug.id, logo.id]
    assert [e["slug"] for e in found.mapping] == ["mug", "acme"]
    assert [i.slug for i in found.items] == ["mug", "acme"]


def test_label_rebuilds_the_map_of_a_set_given_as_it_is(db):
    user = make_user(db)
    photo, clip = _asset(db, user), _asset(db, user, video=True)
    _element(db, user, "anna", "character", [photo, clip])
    mapping = element_refs.label(db, user.id, "@anna waves", (), [image_refs.Reference(image_refs.LIBRARY, photo.id)],
                                 [video_refs.VideoRef(video_refs.LIBRARY, clip.id, 3.0)])
    assert mapping == [{"slug": "anna", "name": "Anna", "category": "character", "photos": [1], "videos": [1]}]


def test_element_used_is_one_event_per_element_and_key(db, monkeypatch):
    from app.services import analytics

    user = make_user(db)
    item = _element(db, user, "anna", "character", [])
    sent = []
    monkeypatch.setattr(analytics, "capture", lambda **kw: sent.append(kw))
    element_refs.capture_used(user.id, [item, item], "video", "gen-1")
    element_refs.capture_used(user.id, [item], "video", "gen-1")
    assert [s["properties"] for s in sent] == [{"category": "character", "surface": "video"}] * 2
    assert sent[0]["uuid"] == sent[1]["uuid"]  # the same key collapses in product analytics


def test_a_finished_prompt_names_each_element_by_its_reference_files(db):
    """The Video Director's prompt (``prompt_as_is``) keeps ``@maya`` out of what Seedance reads: her name and the
    reference photos that are hers in the frozen set; an element with none of its files in, its name; an ``@`` of
    no element of theirs, as written (MEDIA video-director-plan)."""
    user = make_user(db)
    _element(db, user, "maya", "character", [_asset(db, user)])
    _element(db, user, "shop", "location", [])
    words = "Maya - @maya . She walks into @shop and waves at @nobody. @maya smiles."
    mapping = [{"slug": "maya", "name": "Maya", "category": "character", "photos": [1, 2], "videos": []}]
    assert element_refs.name_in_prompt(db, user.id, words, mapping) == (
        "Maya - Maya (reference photos 1–2) . She walks into Shop and waves at @nobody. Maya smiles.")
    assert element_refs.name_in_prompt(db, user.id, "no elements here", mapping) == "no elements here"


# ─── voices ──────────────────────────────────────




def _sample(db, user, seconds=6.0) -> MediaAsset:
    asset_id = uuid.uuid4()
    asset = MediaAsset(id=asset_id, user_id=user.id, r2_key=f"{user.id}/library/{asset_id}.mp3",
                       public_url=f"http://media/{asset_id}.mp3", media_type="audio", mime_type="audio/mpeg",
                       file_size=4, file_name="maya.mp3", status="uploaded", duration_seconds=seconds)
    db.add(asset)
    db.commit()
    return asset


def test_a_voice_brings_its_sample_as_reference_audio_after_the_users_own(db):
    user = make_user(db)
    face, sample, own = _asset(db, user), _sample(db, user), _sample(db, user, seconds=4.0)
    _element(db, user, "maya", "character", [face])
    _element(db, user, "maya-voice", "voice", [sample])
    found = element_refs.resolve(db, user, SEEDANCE, "@maya says hi in the voice of @maya-voice", (), (),
                                 ([], [], [video_refs.VideoRef(video_refs.LIBRARY, own.id, 4.0)]))
    assert [a.id for a in found.audios] == [own.id, sample.id]
    assert found.audios[1].seconds == 6.0 and found.audios[1].name == "maya.mp3"
    assert found.mapping[1] == {"slug": "maya-voice", "name": "Maya-Voice", "category": "voice", "photos": [],
                                "videos": [], "audios": [2]}
    assert "reference audio 2: Maya-Voice — the voice" in element_refs.describe(found.mapping)[1]
    assert element_refs.name_in_prompt(db, user.id, "@maya-voice", found.mapping) == "Maya-Voice (reference audio 2)"


def test_a_voice_left_out_is_said_on_a_model_beside_a_frame_and_past_the_limit(db):
    user = make_user(db)
    sample = _sample(db, user)
    _element(db, user, "maya-voice", "voice", [sample])
    found = element_refs.resolve(db, user, GROK, "she speaks in @maya-voice")
    assert found.audios == [] and found.left_out == [
        {"slug": "maya-voice", "name": "Maya-Voice", "kind": "audio", "count": 1, "reason": "model"}]
    assert element_refs.notes(found.left_out, GROK) == ["Grok Imagine Lite doesn't take @maya-voice's voice — Seedance or HappyWan does."]
    framed = element_refs.resolve(db, user, SEEDANCE, "@maya-voice", (), (FIRST_FRAME,))
    assert framed.audios == [] and framed.left_out[0]["reason"] == "frame"
    assert [a.id for a in element_refs.resolve(db, user, SEEDANCE, "@maya-voice").audios] == [sample.id]
    full = [video_refs.VideoRef(video_refs.LIBRARY, _sample(db, user, 5.0).id, 5.0) for _ in range(3)]
    over = element_refs.resolve(db, user, SEEDANCE, "@maya-voice", (), (), ([], [], full))
    assert len(over.audios) == 3 and over.left_out[0]["reason"] == "limit"
    unread = _sample(db, user, seconds=None)
    _element(db, user, "fresh", "voice", [unread])
    assert element_refs.resolve(db, user, SEEDANCE, "@fresh").left_out[0]["reason"] == "unread"


# ─── a character's own voice and places ───────────────────────


def test_a_characters_own_voice_joins_by_itself_and_its_places_never_do(db):
    user = make_user(db)
    face, sample, room = _asset(db, user), _sample(db, user), _asset(db, user)
    voice = _element(db, user, "maya-voice", "voice", [sample])
    place = _element(db, user, "studio", "location", [room])
    coat = _element(db, user, "coat", "prop", [_asset(db, user)])
    maya = _element(db, user, "maya", "character", [face])
    maya.voice_id, maya.location_ids, maya.prop_ids = voice.id, [str(place.id)], [str(coat.id)]
    db.commit()
    found = element_refs.resolve(db, user, SEEDANCE, "@maya says hi")
    assert [p.id for p in found.photos] == [face.id] and [a.id for a in found.audios] == [sample.id]
    assert [i.slug for i in found.items] == ["maya", "maya-voice"]
    assert found.mapping[1]["speaks_for"] == ["Maya"]
    assert element_refs.describe(found.mapping)[1] == (
        "reference audio 1: Maya-Voice — Maya's own voice: Maya says new words in the exact voice and accent of this "
        "reference audio")
    # The finished prompt says it at the character's first mention, as the words never named the voice.
    assert element_refs.name_in_prompt(db, user.id, "@maya says hi, @maya smiles", found.mapping) == (
        "Maya (reference photo 1; speaks in the exact voice and accent of reference audio 1) says hi, Maya smiles")
    # Named too: once, and said where it is named.
    named = element_refs.resolve(db, user, SEEDANCE, "@maya speaks in @maya-voice")
    assert [a.id for a in named.audios] == [sample.id]
    assert element_refs.name_in_prompt(db, user.id, "@maya speaks in @maya-voice", named.mapping) == (
        "Maya (reference photo 1) speaks in Maya-Voice (reference audio 1)")
    # A model that takes no audio: the voice is said as left out, as a named one is.
    assert element_refs.resolve(db, user, GROK, "@maya says hi").left_out[-1]["kind"] == "audio"
