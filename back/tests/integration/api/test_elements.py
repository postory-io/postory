"""Elements routes: create, read, update and delete
work on the user's own items only; slug, limit, empty and image refusals carry codes; a
deleted file leaves its item working; a held file's delete is refused, then forced."""

from __future__ import annotations

import uuid

import pytest

from app.database import SessionLocal
from app.models.element import Element
from app.models.media_asset import MediaAsset
from app.services import elements as svc
from tests.factories import make_user
from tests.factories.users import auth_headers
from tests.integration.api.test_chat_attachments_library import library_file
from tests.support.fakes.r2 import r2  # noqa: F401

pytestmark = pytest.mark.integration


def _create(client, headers, **body) -> dict:
    resp = client.post("/api/elements", json={"name": "Brand name", "text": "Postory", **body}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _list(client, headers) -> list[dict]:
    return client.get("/api/elements", headers=headers).json()["items"]


def test_a_create_is_committed(raw_client, db, user):
    """Through the real get_db, read back by a fresh session."""
    made = _create(raw_client, auth_headers(user))
    with SessionLocal() as fresh:
        assert fresh.get(Element, uuid.UUID(made["id"])).text == "Postory"


def test_another_users_item_is_404_and_stays(client, db, user, as_user):
    other = make_user(db)
    theirs = _create(client, auth_headers(other))
    for resp in (
        client.put(f"/api/elements/{theirs['id']}", json={"name": "Mine"}, headers=as_user),
        client.delete(f"/api/elements/{theirs['id']}", headers=as_user),
    ):
        assert resp.status_code == 404 and resp.json()["code"] == "element_not_found"
    assert _list(client, as_user) == []
    assert [i["name"] for i in _list(client, auth_headers(other))] == ["Brand name"]
    assert svc.get_element(db, user.id, theirs["id"]) is None
    assert str(svc.get_element(db, other.id, "$Brand-Name").id) == theirs["id"]
    assert str(svc.get_element(db, other.id, theirs["id"]).id) == theirs["id"]


def test_signed_out_is_401(client):
    assert client.get("/api/elements").status_code == 401


def test_a_taken_slug_is_refused(client, as_user):
    _create(client, as_user, slug="logo")
    other = _create(client, as_user, slug="other")
    for resp in (
        client.post("/api/elements", json={"name": "L", "text": "t", "slug": "logo"}, headers=as_user),
        client.put(f"/api/elements/{other['id']}", json={"slug": "logo"}, headers=as_user),
    ):
        assert resp.status_code == 409 and resp.json()["code"] == "element_slug_taken"
    # Its own slug sent back is no clash.
    assert client.put(f"/api/elements/{other['id']}", json={"slug": "other"}, headers=as_user).status_code == 200


@pytest.mark.parametrize("slug", ["2logo", "50", "-logo", "lo--go", "logo_1", "логотип", "", "a" * 65, "a" * 32])
def test_a_bad_slug_is_422(client, as_user, slug):
    resp = client.post("/api/elements", json={"name": "Logo", "text": "t", "slug": slug}, headers=as_user)
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"][0]["loc"][-1] == "slug"


@pytest.mark.parametrize("name, slug", [
    ("2026 launch", "element-2026-launch"), ("Назва бренду", "nazva-brendu"), ("Brand color!", "brand-color"),
    ("9" * 80, "element-" + "9" * 56),
])
def test_a_derived_slug_starts_with_a_letter(client, as_user, name, slug):
    assert _create(client, as_user, name=name)["slug"] == slug


def test_a_name_with_no_latin_form_gets_a_short_slug(client, as_user):
    made = _create(client, as_user, name="商标")["slug"]
    assert made.startswith("element-") and len(made) == len("element-") + 6


def test_field_limits_are_422(client, as_user):
    for body in ({"name": "x" * 81}, {"name": "  "}, {"text": "x" * 2001}):
        resp = client.post("/api/elements", json={"name": "N", "text": "t", **body}, headers=as_user)
        assert resp.status_code == 422, resp.text
    assert len(_create(client, as_user, text="x" * 2000)["text"]) == 2000


def test_characters_the_database_cannot_hold_are_dropped(client, as_user):
    resp = client.post("/api/elements", headers={**as_user, "Content-Type": "application/json"},
                       content=r'{"name": "N\u0000", "text": "a\u0000b\ud800"}'.encode())
    assert resp.status_code == 201, resp.text
    assert (resp.json()["name"], resp.json()["text"]) == ("N", "ab")


def test_the_cap_is_refused(client, db, user, as_user):
    db.add_all(Element(user_id=user.id, name="n", slug=f"n-{i}", text="t") for i in range(99))
    db.commit()
    _create(client, as_user)
    resp = client.post("/api/elements", json={"name": "N", "text": "t"}, headers=as_user)
    assert resp.status_code == 400
    assert (resp.json()["code"], resp.json()["limit"]) == ("element_limit_reached", 100)


def test_four_files_in_order_and_a_fifth_refused(client, db, user, as_user, r2):
    files = [library_file(db, r2, user, f"image {i}".encode()) for i in range(5)]
    files[0].width, files[0].height, files[0].alt_text = 10, 20, "a logo"
    db.commit()
    ids = [str(f.id) for f in (files[2], files[0], files[1], files[3])]
    made = _create(client, as_user, text="", category="prop", asset_ids=ids)
    assert [i["asset_id"] for i in made["images"]] == ids
    assert made["images"][1] == {"asset_id": ids[1], "url": files[0].public_url, "width": 10, "height": 20,
                                 "alt_text": "a logo", "available": True, "media_type": "image",
                                 "duration_seconds": None, "file_name": "lib.jpg"}
    five = [str(f.id) for f in files]
    assert client.post("/api/elements", json={"name": "N", "category": "prop", "asset_ids": five},
                       headers=as_user).status_code == 422
    assert client.put(f"/api/elements/{made['id']}", json={"asset_ids": five}, headers=as_user).status_code == 422
    swapped = client.put(f"/api/elements/{made['id']}", json={"asset_ids": ids[::-1]}, headers=as_user)
    assert [i["asset_id"] for i in swapped.json()["images"]] == ids[::-1]


def test_only_the_users_own_confirmed_files_are_taken(client, db, user, as_user, r2):
    pending = library_file(db, r2, user, b"pending")
    pending.status = "pending"
    db.commit()
    theirs = library_file(db, r2, make_user(db), b"theirs")
    theirs_video = library_file(db, r2, make_user(db), b"their video", mime="video/mp4", media_type="video")
    mine = _create(client, as_user)
    for bad in (pending.id, theirs.id, theirs_video.id, uuid.uuid4()):
        for resp in (
            client.post("/api/elements", json={"name": "N", "category": "prop", "asset_ids": [str(bad)]},
                        headers=as_user),
            client.put(f"/api/elements/{mine['id']}", json={"asset_ids": [str(bad)]}, headers=as_user),
        ):
            assert resp.status_code == 422, resp.text
            assert (resp.json()["code"], resp.json()["asset_ids"]) == ("element_asset_unavailable", [str(bad)])


def test_an_item_needs_a_text_or_an_image(client, db, user, as_user, r2):
    db.commit()  # the refusal below rolls the shared session back
    none = client.post("/api/elements", json={"name": "N", "text": "  "}, headers=as_user)
    assert none.status_code == 422 and none.json()["code"] == "element_empty"
    mine = _create(client, as_user)
    cleared = client.put(f"/api/elements/{mine['id']}", json={"text": ""}, headers=as_user)
    assert cleared.status_code == 422 and cleared.json()["code"] == "element_empty"
    assert _list(client, as_user)[0]["text"] == "Postory"
    file = library_file(db, r2, user, b"logo")
    both = client.put(f"/api/elements/{mine['id']}", json={"text": "", "asset_ids": [str(file.id)]}, headers=as_user)
    assert both.status_code == 200 and both.json()["text"] == ""


def test_a_held_file_is_refused_then_forced_and_the_item_lives_on(client, db, user, as_user, r2):
    file, spare = library_file(db, r2, user, b"logo"), library_file(db, r2, user, b"spare")
    item = _create(client, as_user, name="Logo", text="", category="brand", asset_ids=[str(file.id)])
    named = [{"id": item["id"], "name": "Logo"}]

    preview = client.post("/api/media-library/delete/preview", json={"asset_ids": [str(file.id)]}, headers=as_user)
    assert preview.json()["elements"] == named
    refused = client.delete(f"/api/media-library/{file.id}", headers=as_user)
    assert refused.status_code == 409
    detail = refused.json()["detail"]
    assert (detail["code"], detail["post_ids"], detail["elements"]) == ("asset_in_use", [], named)
    bulk = client.post("/api/media-library/delete", json={"asset_ids": [str(file.id)]}, headers=as_user).json()
    assert bulk == {"deleted": [], "in_use": [{"id": str(file.id), "post_ids": [], "elements": named, "skills": []}],
                    "failed": [], "not_found": []}
    assert db.get(MediaAsset, file.id).deleted_at is None

    assert client.delete(f"/api/media-library/{file.id}?force=true", headers=as_user).status_code == 204
    gone = {"asset_id": str(file.id), "url": None, "width": None, "height": None, "alt_text": None, "available": False,
            "media_type": None, "duration_seconds": None, "file_name": None}
    assert _list(client, as_user)[0]["images"] == [gone]

    # Still editable with the gone file kept; no other item may take it.
    renamed = client.put(f"/api/elements/{item['id']}", headers=as_user,
                         json={"name": "Old logo", "text": "", "asset_ids": [str(file.id)]})
    assert renamed.status_code == 200, renamed.text
    added = client.put(f"/api/elements/{item['id']}", headers=as_user,
                       json={"asset_ids": [str(file.id), str(spare.id)]})
    assert [i["available"] for i in added.json()["images"]] == [False, True]
    emptied = client.put(f"/api/elements/{item['id']}", json={"asset_ids": [str(file.id)]}, headers=as_user)
    assert emptied.status_code == 422 and emptied.json()["code"] == "element_empty"
    taken = client.post("/api/elements", json={"name": "N", "category": "brand", "asset_ids": [str(file.id)]},
                        headers=as_user)
    assert taken.json()["code"] == "element_asset_unavailable"


def test_the_category_is_other_without_files_and_required_with_them(client, db, user, as_user, r2):
    db.commit()  # the refusal below rolls the shared session back
    plain = _create(client, as_user)
    assert plain["category"] == "other"
    file = library_file(db, r2, user, b"anna")
    bare = client.post("/api/elements", json={"name": "Anna", "asset_ids": [str(file.id)]}, headers=as_user)
    assert bare.status_code == 422 and bare.json()["code"] == "element_category_required"
    odd = client.post("/api/elements", headers=as_user,
                      json={"name": "Anna", "category": "style", "asset_ids": [str(file.id)]})
    assert odd.status_code == 422
    anna = _create(client, as_user, name="Anna", text="", category="character", asset_ids=[str(file.id)])
    assert anna["category"] == "character"
    moved = client.put(f"/api/elements/{anna['id']}", json={"category": "location"}, headers=as_user)
    assert moved.status_code == 200 and moved.json()["category"] == "location"
    kept = client.put(f"/api/elements/{anna['id']}", json={"name": "Anna B"}, headers=as_user)
    assert kept.json()["category"] == "location"
    assert {i["slug"]: i["category"] for i in _list(client, as_user)} == {"brand-name": "other", "anna": "location"}


def test_a_deleted_item_lets_its_file_go(client, db, user, as_user, r2):
    file = library_file(db, r2, user, b"logo")
    item = _create(client, as_user, category="prop", asset_ids=[str(file.id)])
    assert client.delete(f"/api/elements/{item['id']}", headers=as_user).status_code == 204
    assert db.get(MediaAsset, file.id).deleted_at is None
    assert client.delete(f"/api/media-library/{file.id}", headers=as_user).status_code == 204


def test_account_erasure_removes_the_items(client, db, user, as_user):
    from app.services.user_deletion import purge_user_data

    _create(client, as_user)
    purge_user_data(db, user)
    assert db.query(Element).filter(Element.user_id == user.id).count() == 0


def test_a_rename_rewrites_the_slug_in_the_users_skills(client, db, user, as_user):
    """Plan decision 7: a renamed element keeps the skills that call it working — `@old`
    becomes `@new` in their instructions; a longer slug that only starts with it stays."""
    from tests.factories.skills import make_skills

    item = _create(client, as_user, name="Anna")
    calls, other = make_skills(db, user.id, "calls-anna", "names-anna-two")
    calls.instructions = "Write as (@anna) would; sign as @anna."
    other.instructions = "Mention @anna-two only."
    db.commit()

    renamed = client.put(f"/api/elements/{item['id']}", headers=as_user, json={"slug": "maria"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["skills_rewritten"] == 1
    db.expire_all()
    assert calls.instructions == "Write as (@maria) would; sign as @maria."
    assert other.instructions == "Mention @anna-two only."

    same = client.put(f"/api/elements/{item['id']}", headers=as_user, json={"text": "Changed"})
    assert same.json()["skills_rewritten"] == 0


def test_a_rename_rewrites_a_skill_at_its_length_cap(client, db, user, as_user):
    """A skill at SKILL_INSTRUCTIONS_MAX still takes the longer slug — an `@old`
    left behind would silently stop calling the item."""
    from app.schemas.skill import SKILL_INSTRUCTIONS_MAX
    from tests.factories.skills import make_skills

    item = _create(client, as_user, name="Al")
    (full,) = make_skills(db, user.id, "calls-al")
    head = "Sign as @al. "
    full.instructions = head + "x" * (SKILL_INSTRUCTIONS_MAX - len(head))
    db.commit()

    renamed = client.put(f"/api/elements/{item['id']}", headers=as_user, json={"slug": "alexandra"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["skills_rewritten"] == 1
    db.expire_all()
    assert full.instructions.startswith("Sign as @alexandra. ")


def test_element_created_is_sent_for_server_sources_only(client, db, user, as_user, monkeypatch):
    """The app's own forms send element_created from the browser; agent, MCP and API from here."""
    from app.schemas.element import CreateElementRequest

    sent = []
    monkeypatch.setattr(svc.analytics, "capture", lambda **kw: sent.append(kw))
    _create(client, as_user, name="From the form")
    assert sent == []
    svc.create_element(db, user.id, CreateElementRequest(name="Said to the agent", text="Hi"), source="agent")
    assert [(s["event"], s["properties"]["source"], s["properties"]["category"]) for s in sent] == [
        ("element_created", "agent", "other")]


def test_a_character_prop_or_location_keeps_photos_only(client, db, user, as_user, r2):
    """A video goes in a brand or other element only: models take who or what from photos."""
    photo = library_file(db, r2, user, b"photo")
    clip = library_file(db, r2, user, b"clip", mime="video/mp4", media_type="video")
    db.commit()  # the refusals below roll the shared session back
    for category in ("character", "prop", "location"):
        resp = client.post("/api/elements", json={"name": "N", "category": category, "asset_ids": [str(clip.id)]},
                           headers=as_user)
        assert resp.status_code == 422, resp.text
        assert (resp.json()["code"], resp.json()["category"]) == ("element_video_not_allowed", category)
    brand = _create(client, as_user, name="Intro", category="brand", asset_ids=[str(clip.id)])
    other = _create(client, as_user, name="Move", category="other", asset_ids=[str(photo.id), str(clip.id)])
    assert other["category"] == "other"
    # A brand with a video can't become a character; a character can't take a video.
    turned = client.put(f"/api/elements/{brand['id']}", json={"category": "character"}, headers=as_user)
    assert turned.status_code == 422 and turned.json()["code"] == "element_video_not_allowed"
    mia = _create(client, as_user, name="Mia", category="character", asset_ids=[str(photo.id)])
    added = client.put(f"/api/elements/{mia['id']}", json={"asset_ids": [str(photo.id), str(clip.id)]}, headers=as_user)
    assert added.status_code == 422 and added.json()["code"] == "element_video_not_allowed"
    both = client.put(f"/api/elements/{mia['id']}", json={"category": "other", "asset_ids": [str(photo.id), str(clip.id)]},
                      headers=as_user)
    assert both.status_code == 200 and both.json()["category"] == "other"
    # Text alone is "other".
    assert _create(client, as_user, name="CTA")["category"] == "other"


def _audio(db, user, *, mime="audio/mpeg", seconds=6.0) -> MediaAsset:
    asset_id = uuid.uuid4()
    asset = MediaAsset(id=asset_id, user_id=user.id, r2_key=f"{user.id}/library/{asset_id}.mp3",
                       public_url=f"http://media/{asset_id}.mp3", media_type="audio", mime_type=mime, file_size=4,
                       file_name="maya-voice.mp3", status="uploaded", duration_seconds=seconds)
    db.add(asset)
    db.commit()
    return asset


def test_a_voice_keeps_one_mp3_or_wav_sample_and_only_a_voice_keeps_audio(client, db, user, as_user, r2):
    """A voice is one audio sample of 2-15 s; no other category holds audio."""
    sample, other = _audio(db, user), _audio(db, user)
    long, m4a, unread = _audio(db, user, seconds=20.0), _audio(db, user, mime="audio/mp4"), _audio(db, user, seconds=None)
    photo = library_file(db, r2, user, b"photo")
    db.commit()
    voice = _create(client, as_user, name="Maya voice", category="voice", text="warm, low", asset_ids=[str(sample.id)])
    assert voice["category"] == "voice"
    file = voice["images"][0]
    assert (file["media_type"], file["duration_seconds"], file["file_name"]) == ("audio", 6.0, "maya-voice.mp3")
    for files in ([sample, other], [long], [m4a], [photo]):
        resp = client.post("/api/elements", json={"name": "V", "category": "voice",
                                                  "asset_ids": [str(f.id) for f in files]}, headers=as_user)
        assert resp.status_code == 422 and resp.json()["code"] == "element_voice_sample", resp.text
    # A length the worker has not read yet passes (just uploaded); a text-only voice too.
    assert _create(client, as_user, name="Fresh", category="voice", asset_ids=[str(unread.id)])["category"] == "voice"
    assert _create(client, as_user, name="Words", category="voice", text="deep, slow")["images"] == []
    for category in ("character", "brand", "other"):
        resp = client.post("/api/elements", json={"name": "A", "category": category, "asset_ids": [str(sample.id)]},
                           headers=as_user)
        assert resp.status_code == 422 and resp.json()["code"] == "element_audio_not_allowed", resp.text
    # A voice can't turn into a character with its audio, nor take a photo.
    assert client.put(f"/api/elements/{voice['id']}", json={"category": "character"},
                      headers=as_user).json()["code"] == "element_audio_not_allowed"
    assert client.put(f"/api/elements/{voice['id']}", json={"asset_ids": [str(photo.id)]},
                      headers=as_user).json()["code"] == "element_voice_sample"


def test_a_character_links_its_voice_and_places_and_the_links_stay_tidy(client, db, user, as_user):
    """A character's own voice (one) and places (many), set from the character or from the voice or
    place; a link of the wrong kind is refused; a category change or a delete drops the links it no longer fits."""
    voice = _create(client, as_user, name="Anna voice", category="voice", text="warm, low")
    kitchen = _create(client, as_user, name="Kitchen", category="location", text="a small kitchen")
    park = _create(client, as_user, name="Park", category="location", text="a park")
    anna = _create(client, as_user, name="Anna", category="character", text="a woman of 30",
                   voice="@anna-voice", locations=[kitchen["id"], "park"])
    assert anna["voice"] == {"id": voice["id"], "slug": "anna-voice", "name": "Anna voice"}
    assert [loc["slug"] for loc in anna["locations"]] == ["kitchen", "park"]
    by_slug = {i["slug"]: i for i in _list(client, as_user)}
    assert [c["slug"] for c in by_slug["anna-voice"]["characters"]] == ["anna"]
    assert [c["slug"] for c in by_slug["park"]["characters"]] == ["anna"]

    # From the place's side: a new place joins a character's list, and leaving it out takes it off.
    bob = _create(client, as_user, name="Bob", category="character", text="a man")
    office = _create(client, as_user, name="Office", category="location", text="an office", characters=["anna", "bob"])
    assert {c["slug"] for c in office["characters"]} == {"anna", "bob"}
    resp = client.put(f"/api/elements/{office['id']}", json={"characters": ["bob"]}, headers=as_user)
    assert [c["slug"] for c in resp.json()["characters"]] == ["bob"]
    assert [loc["slug"] for loc in client.get("/api/elements", headers=as_user).json()["items"][3]["locations"]] \
        == ["kitchen", "park"]
    # From the voice's side: Bob takes Anna's voice too; "" unlinks Anna's.
    client.put(f"/api/elements/{voice['id']}", json={"characters": ["anna", "bob"]}, headers=as_user)
    resp = client.put(f"/api/elements/{anna['id']}", json={"voice": ""}, headers=as_user)
    assert resp.status_code == 200 and resp.json()["voice"] is None
    assert {i["slug"]: i for i in _list(client, as_user)}["bob"]["voice"]["slug"] == "anna-voice"

    # The wrong kind, someone else's, or a link a category takes none of: refused, nothing changed.
    for body, field in (({"voice": "kitchen"}, "voice"), ({"locations": ["anna-voice"]}, "locations"),
                        ({"locations": ["nowhere"]}, "locations")):
        resp = client.put(f"/api/elements/{anna['id']}", json=body, headers=as_user)
        assert resp.status_code == 422 and resp.json()["code"] == "element_link_invalid", resp.text
        assert resp.json()["field"] == field
    resp = client.put(f"/api/elements/{kitchen['id']}", json={"voice": "anna-voice"}, headers=as_user)
    assert resp.json()["code"] == "element_link_invalid"
    resp = client.post("/api/elements", json={"name": "Tag", "text": "#x", "characters": ["anna"]}, headers=as_user)
    assert resp.json()["code"] == "element_link_invalid"
    assert [loc["slug"] for loc in {i["slug"]: i for i in _list(client, as_user)}["anna"]["locations"]] \
        == ["kitchen", "park"]

    # A place deleted leaves the list; a voice deleted leaves Bob with none; a place turned prop leaves it too.
    assert client.delete(f"/api/elements/{kitchen['id']}", headers=as_user).status_code == 204
    assert client.delete(f"/api/elements/{voice['id']}", headers=as_user).status_code == 204
    client.put(f"/api/elements/{park['id']}", json={"category": "prop"}, headers=as_user)
    items = {i["slug"]: i for i in _list(client, as_user)}
    assert items["anna"]["locations"] == [] and items["bob"]["voice"] is None
    assert [loc["slug"] for loc in items["bob"]["locations"]] == ["office"]
    db.expire_all()
    assert db.get(Element, uuid.UUID(anna["id"])).location_ids == []
    # A character turned prop loses its own links.
    client.put(f"/api/elements/{bob['id']}", json={"category": "prop"}, headers=as_user)
    assert {i["slug"]: i for i in _list(client, as_user)}["office"]["characters"] == []


def test_a_characters_props_link_as_its_places_do(client, db, user, as_user):
    """A character's clothes and things, set from either side; its places are a list of their own."""
    coat = _create(client, as_user, name="Red coat", category="prop", text="a red wool coat")
    park = _create(client, as_user, name="Park", category="location", text="a park")
    anna = _create(client, as_user, name="Anna", category="character", text="a woman of 30", props=["red-coat"],
                   locations=["park"])
    assert [p["slug"] for p in anna["props"]] == ["red-coat"] and [p["slug"] for p in anna["locations"]] == ["park"]
    glasses = _create(client, as_user, name="Glasses", category="prop", text="round glasses", characters=["anna"])
    assert [c["slug"] for c in glasses["characters"]] == ["anna"]
    items = {i["slug"]: i for i in _list(client, as_user)}
    assert [p["slug"] for p in items["anna"]["props"]] == ["red-coat", "glasses"]
    assert [c["slug"] for c in items["red-coat"]["characters"]] == ["anna"]
    # Each list takes its own kind, on a character only.
    for item, body, field in ((anna, {"props": ["park"]}, "props"), (anna, {"locations": ["glasses"]}, "locations"),
                              (coat, {"props": ["glasses"]}, "props")):
        resp = client.put(f"/api/elements/{item['id']}", json=body, headers=as_user)
        assert resp.status_code == 422 and resp.json()["field"] == field, resp.text
    # Left out from the prop's side, deleted, or of another kind now: off the list, the place untouched.
    client.put(f"/api/elements/{glasses['id']}", json={"characters": []}, headers=as_user)
    assert [p["slug"] for p in {i["slug"]: i for i in _list(client, as_user)}["anna"]["props"]] == ["red-coat"]
    client.put(f"/api/elements/{anna['id']}", json={"props": ["glasses", "red-coat"]}, headers=as_user)
    assert client.delete(f"/api/elements/{coat['id']}", headers=as_user).status_code == 204
    client.put(f"/api/elements/{glasses['id']}", json={"category": "other"}, headers=as_user)
    db.expire_all()
    row = db.get(Element, uuid.UUID(anna["id"]))
    assert row.prop_ids == [] and row.location_ids == [park["id"]]
