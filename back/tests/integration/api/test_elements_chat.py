"""The Elements changed and read in a chat: an item saved, changed and deleted by the same
path Settings uses, its images from this chat's photos by number, each change undone once; an item the agent
finds itself ("use my logo") brings its images as this turn's photos. No model is called."""

from __future__ import annotations

import asyncio
import io
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from PIL import Image

from app.agents.graph.agent_v2 import user_settings_adapters as adapters
from app.agents.graph.agent_v2 import validate
from app.agents.graph.agent_v2.actions import ManageAction
from app.agents.graph.agent_v2.calendar_adapters import settings_op
from app.agents.graph.manage_finalize import _settings_text
from app.agents.graph.pipeline import manage, manage_settings, photo_notes
from app.agents.graph.pipeline.manage_schemas import ManageOperation
from app.agents.graph.pipeline.manage_settings import run_settings_ops, settings_block
from app.agents.shared.constants import SETTINGS_CHANGES_KEY
from app.models.element import Element
from app.models.chat_attachment import ChatAttachment
from app.models.media_asset import MediaAsset
from app.services import settings_changes as changes
from app.services.chat_attachments import registry
from app.services.media_types import ALLOWED_VIDEO_TYPES
from tests.factories.adk_sessions import fake_adk  # noqa: F401
from tests.integration.api.test_element_photos import chat, item  # noqa: F401  (fixtures)
from tests.integration.api.test_chat_photo_turns import (  # noqa: F401  (fixtures)
    _graph_dispatch,
    dispatched,
    photo,
)
from tests.integration.api.test_chat_attachments_library import BUCKET
from tests.support.fakes.r2 import r2  # noqa: F401
from tests.support.fakes.redis import fake_redis  # noqa: F401

pytestmark = pytest.mark.integration


def _photo(db, user, r2, colour):
    """A chat photo whose bytes are in storage (a save copies them)."""
    photo_id = photo(db, user)
    buffer = io.BytesIO()
    Image.new("RGB", (40, 30), colour).save(buffer, "JPEG")
    r2.put_object(Bucket=BUCKET, Key=db.get(ChatAttachment, photo_id).r2_key, Body=buffer.getvalue())
    return photo_id


def _run(state, *ops):
    state.pop(SETTINGS_CHANGES_KEY, None)
    out = asyncio.run(run_settings_ops(state, list(ops)))
    return out, state[SETTINGS_CHANGES_KEY]


def _save(**fields):
    return ManageOperation(action="save_element", **fields)


def _state(chat, user):
    state = chat.state()
    state["_user_id"], state["_session_id"] = str(user.id), chat.sid
    return state


def _one(db, user, slug):
    db.expire_all()
    return db.query(Element).filter(Element.user_id == user.id, Element.slug == slug).first()


def test_an_item_is_saved_from_a_chat_photo_changed_deleted_and_each_undone(chat, db, user, r2):
    chat.send("save this as our logo", attachment_ids=[_photo(db, user, r2, c) for c in ("red", "blue")])
    state = _state(chat, user)
    out, held = _run(state, _save(element_name="Our logo", element_text="A green leaf", element_photos=[1],
                                  element_category="brand"))
    assert (out["done"], out["failed"]) == (1, 0), held
    row = _one(db, user, "our-logo")
    asset = db.get(MediaAsset, row.asset_ids[0])  # the photo is in the library now, and kept
    assert asset.keep_in_library and asset.user_id == user.id and (row.name, row.text) == ("Our logo", "A green leaf")
    assert row.category == "brand"
    [made] = held["cards"]
    verbatim: dict = {}
    text = _settings_text(held, verbatim)
    assert text == "Saved [[SET1]] to your elements. Type [[SET2]] to use it."
    assert verbatim == {"[[SET1]]": "Our logo", "[[SET2]]": "@our-logo"}
    assert "ELEMENTS (@slug: name, category): @our-logo: Our logo, brand" in settings_block(state)

    # A photo added beside the one it has; then its text alone; then its images taken off.
    _out, held = _run(state, _save(element="our-logo", element_photos=[2], element_keep_images=True))
    assert len(_one(db, user, "our-logo").asset_ids) == 2 and _one(db, user, "our-logo").asset_ids[0] == str(asset.id)
    changes.undo(db, user, held["cards"][0]["setting"])
    assert _one(db, user, "our-logo").asset_ids == [str(asset.id)]
    _out, held = _run(state, _save(element="@our-logo", element_text="A red leaf", element_name="Logo"))
    row = _one(db, user, "our-logo")
    assert (row.name, row.text, row.asset_ids) == ("Logo", "A red leaf", [str(asset.id)])
    assert _settings_text(held, {}) == "Updated [[SET1]] in your elements."
    changes.undo(db, user, held["cards"][0]["setting"])
    _out, held = _run(state, _save(element="our-logo", element_photos=[]))
    assert _one(db, user, "our-logo").asset_ids == []
    changes.undo(db, user, held["cards"][0]["setting"])

    _out, held = _run(state, ManageOperation(action="delete_element", element="our-logo"))
    assert _one(db, user, "our-logo") is None and db.get(MediaAsset, asset.id).deleted_at is None
    assert _settings_text(held, {}) == "Deleted [[SET1]] from your elements."
    changes.undo(db, user, held["cards"][0]["setting"])
    back = _one(db, user, "our-logo")
    assert (back.name, back.text, back.asset_ids) == ("Our logo", "A green leaf", [str(asset.id)])
    changes.undo(db, user, made["setting"])  # the new item's Undo, by its slug: deleted; the file stays
    assert _one(db, user, "our-logo") is None and db.get(MediaAsset, asset.id).deleted_at is None


def test_an_undo_never_overwrites_a_later_edit_and_drops_a_file_deleted_since(chat, db, user, r2):
    row, [asset] = item(db, r2, user, "logo", text="one")
    state = _state(chat, user)
    _out, held = _run(state, _save(element="logo", element_text="two"))
    setting = held["cards"][0]["setting"]
    _one(db, user, "logo").text = "edited in Settings"
    db.commit()
    with pytest.raises(changes.SettingRefused) as refused:
        changes.undo(db, user, setting)
    assert refused.value.code == "changed"

    _out, held = _run(state, ManageOperation(action="delete_element", element="logo"))
    db.get(MediaAsset, asset.id).deleted_at = datetime.now(timezone.utc)
    db.commit()
    changes.undo(db, user, held["cards"][0]["setting"])
    assert (_one(db, user, "logo").text, _one(db, user, "logo").asset_ids) == ("edited in Settings", [])

    _pic, [only] = item(db, r2, user, "pic")
    _out, held = _run(state, ManageOperation(action="delete_element", element="pic"))
    db.get(MediaAsset, only.id).deleted_at = datetime.now(timezone.utc)
    db.commit()
    with pytest.raises(changes.SettingRefused) as gone:
        changes.undo(db, user, held["cards"][0]["setting"])
    assert gone.value.code == "element_gone"


def test_an_items_command_is_changed_and_undone_and_a_taken_or_bad_one_is_refused(chat, db, user, r2):
    row, _assets = item(db, r2, user, "logo", text="leaf", images=0)
    item(db, r2, user, "mood", text="calm", images=0)
    state = _state(chat, user)
    _out, held = _run(state, _save(element="logo", new_slug="@Our-Logo"))
    setting = held["cards"][0]["setting"]
    assert (setting["element_before"]["slug"], setting["element_after"]["slug"]) == ("logo", "our-logo")
    verbatim: dict = {}
    assert _settings_text(held, verbatim) == "Updated [[SET1]] in your elements. Type [[SET2]] to use it."
    assert verbatim["[[SET2]]"] == "@our-logo"
    db.expire_all()
    assert (db.get(Element, row.id).slug, db.get(Element, row.id).text) == ("our-logo", "leaf")

    for bad, words in (("mood", "@mood is already taken. Choose another."), ("@2fast", "@2fast can't be a command: start with a letter")):
        out, held = _run(state, _save(element="our-logo", new_slug=bad))
        assert out["done"] == 0 and words in held["failures"][0]
    out, held = _run(state, _save(element_name="Second", element_text="x", new_slug="mood"))
    assert out["done"] == 0 and "@mood is already taken" in held["failures"][0] and _one(db, user, "second") is None

    changes.undo(db, user, setting)
    db.expire_all()
    assert db.get(Element, row.id).slug == "logo"
    # The old command taken since: the Undo is refused, nothing changes.
    _out, held = _run(state, _save(element="logo", new_slug="leaf"))
    item(db, r2, user, "logo", text="other", images=0)
    with pytest.raises(changes.SettingRefused) as refused:
        changes.undo(db, user, held["cards"][0]["setting"])
    assert refused.value.code == "slug_taken"
    _out, held = _run(state, _save(element_name="Third", element_text="x", new_slug="my-third"))
    assert _one(db, user, "my-third").name == "Third"


def test_what_cannot_be_saved_says_why_and_changes_nothing(chat, db, user, r2):
    video, [mime, *_] = photo(db, user), list(ALLOWED_VIDEO_TYPES)
    chat.send("these", attachment_ids=[photo(db, user), video])
    db.query(ChatAttachment).filter(ChatAttachment.id == video).update({"mime_type": mime})
    db.commit()
    item(db, r2, user, "pack", images=4)
    state = _state(chat, user)
    before = db.query(MediaAsset).filter(MediaAsset.user_id == user.id).count()

    def why(*ops):
        out, held = _run(state, *ops)
        assert out["done"] == 0
        return (held["asks"] or held["failures"])[0]

    assert "call that element" in why(_save(element_text="x"))
    assert "What should it hold" in why(_save(element_name="X"))
    assert "up to 4 images" in why(_save(element="pack", element_photos=[1], element_keep_images=True))
    assert "What is it" in why(_save(element_name="X", element_photos=[1]))
    assert "video" in why(_save(element_name="X", element_photos=[2], element_category="prop"))
    assert "no photo 9" in why(_save(element_name="X", element_photos=[9], element_category="prop"))
    assert "What should I change" in why(_save(element="pack"))
    assert "Which element" in why(ManageOperation(action="delete_element"))
    assert why(ManageOperation(action="delete_element", element="nope"))
    assert why(_save(element="pack", element_photos=[]))  # it would hold nothing
    db.expire_all()
    assert db.query(MediaAsset).filter(MediaAsset.user_id == user.id).count() == before
    assert db.query(Element).filter(Element.user_id == user.id).count() == 1


def test_the_old_graphs_change_rewrites_the_stored_text(chat, db, user, r2, monkeypatch):
    item(db, r2, user, "about", text="We sell tea.", images=0)
    asked = []

    class _Llm:
        async def complete(self, prompt, **kw):
            asked.append(prompt)
            return {"text": "We sell tea and coffee."}

    monkeypatch.setattr("app.services.llm.get_llm_client", lambda: _Llm())
    _out, _held = _run(_state(chat, user), _save(element="about", element_change="we also sell coffee"))
    assert _one(db, user, "about").text == "We sell tea and coffee."
    assert "We sell tea." in asked[0] and "we also sell coffee" in asked[0]


def test_the_old_graphs_planner_sees_the_chats_photos(chat, db, user, r2):
    assert manage._photo_lines(_state(chat, user)) == ""
    chat.send("save it", attachment_ids=[photo(db, user)])
    assert "Photo 1" in manage._photo_lines(_state(chat, user))


def test_the_v2_action_is_checked_and_runs_as_the_same_op(chat, db, user, r2):
    chat.send("here", attachment_ids=[photo(db, user)])
    state = _state(chat, user)

    def codes(**fields):
        state["_turn_message"] = "here"
        action = ManageAction(kind="manage", settings_quote="here", **fields)
        return [(e["field"], e["code"]) for e in validate.check_settings(state, 1, action)]

    assert codes(op="save_element", element_name="L", element_photos=[1], element_category="prop") == []
    assert codes(op="save_element", element_name="L", element_photos=[1]) == [
        ("element_category", "needs_element_category")]
    assert codes(op="save_element", element="l", element_category="character") == []
    assert codes(op="save_element", element_text="words") == [("element_text", "needs_element_text")]
    assert codes(op="save_element", element="l") == [("element_text", "needs_element_change")]
    assert codes(op="save_element", element="l", element_photos=[]) == []
    assert codes(op="save_element", element="l", new_slug="m") == []
    assert codes(op="save_element", element_name="L", element_photos=[4], element_category="prop") == [
        ("element_photos", "no_such_photo")]
    assert codes(op="delete_element") == [("element", "needs_element")]
    op = ManageOperation(**settings_op(ManageAction(
        kind="manage", op="save_element", element_name="L", element_photos=[1], element_keep_images=True,
        new_slug="lo", element_category="location", settings_quote="here")))
    assert (op.new_slug, op.element_category) == ("lo", "location")
    assert (op.action, op.element_name, op.element_text, op.element_photos, op.element_keep_images) == (
        "save_element", "L", None, [1], True)
    assert set(manage_settings.SETTINGS_ACTIONS) >= {"save_element", "delete_element"}


def test_the_agent_lists_the_kit_and_an_item_it_means_becomes_this_turns_photos(chat, db, user, r2):
    item(db, r2, user, "logo", text="green leaf " * 40, images=2)
    item(db, r2, user, "mood", images=1)
    chat.send("a post with my logo", attachment_ids=[photo(db, user)])
    state = _state(chat, user)

    listed = asyncio.run(adapters.read_elements(state))
    by_slug = {i["slug"]: i for i in listed["items"]}
    assert by_slug["logo"]["images"] == 2 and len(by_slug["logo"]["text"]) <= adapters.ELEMENT_LIST_CHARS
    assert [e["n"] for e in state[registry.REGISTRY_KEY]] == [1]  # a list brings nothing

    held = state[registry.REGISTRY_KEY]
    read = asyncio.run(adapters.read_elements(state, "@Logo"))
    assert read["photos"] == [2, 3] and read["text"].startswith("green leaf")
    assert state[registry.REGISTRY_KEY] is held  # grown in place: a parallel read keeps it
    assert 'Photo 2 (@logo "Logo", elements, named in this message)' in photo_notes.photos_facts(state)
    assert registry.turn_photos(state).sent == (held[0]["id"],)  # on hand, never the message's own
    rows = db.query(ChatAttachment).filter(ChatAttachment.source_asset_id.isnot(None)).all()
    assert {r.session_id for r in rows} == {chat.sid} and len(rows) == 2

    again = asyncio.run(adapters.read_elements(state, "logo"))
    other = asyncio.run(adapters.read_elements(state, "mood"))
    assert again["photos"] == [2, 3] and other["photos"] == [4]
    assert len(state[registry.TURN_META_KEY][registry.ELEMENT_PHOTOS_KEY]) == 3
    assert _one(db, user, "logo").last_used_at is not None


def test_a_full_message_an_unknown_item_and_a_gone_file_are_answered(chat, db, user, r2):
    item(db, r2, user, "pack", images=2)
    _mood, [gone] = item(db, r2, user, "mood")
    gone.deleted_at = datetime.now(timezone.utc)
    db.commit()
    chat.send("these", attachment_ids=[photo(db, user) for _ in range(9)])
    state = _state(chat, user)
    full = asyncio.run(adapters.read_elements(state, "pack"))
    assert (full["photos"], full["reason"]) == ("not_added", "element_too_many_photos")
    assert len(state[registry.REGISTRY_KEY]) == 9
    mood = asyncio.run(adapters.read_elements(state, "mood"))
    assert mood["photos"] == "none" and mood["unavailable_images"] is True
    unknown = asyncio.run(adapters.read_elements(state, "nope"))
    assert unknown["error"] == "not_found" and {i["slug"] for i in unknown["items"]} == {"pack", "mood"}
    assert asyncio.run(adapters.read_elements(SimpleNamespace(get=lambda *a: None), ""))["error"] == "no_user"


def test_a_voice_is_saved_from_a_library_audio_and_a_save_files_dollar_n(chat, db, user, r2):
    """"save this voice-over as her voice" — the ElevenLabs file save_file put in Media
    ("$1") or a library audio id becomes a Voice element's sample; it takes no photo."""
    import uuid

    sample = MediaAsset(id=uuid.uuid4(), user_id=user.id, r2_key=f"{user.id}/library/v.mp3", public_url="http://m/v",
                        media_type="audio", mime_type="audio/mpeg", file_size=3, file_name="voice.mp3",
                        status="uploaded", duration_seconds=7.0)
    db.add(sample)
    db.commit()
    chat.send("save this voice-over as her voice")
    state = _state(chat, user)
    state["_turn_message"] = "save this voice-over as her voice"
    action = ManageAction(kind="manage", op="save_element", element_name="Maya voice", element_category="voice",
                          library_file="$1", settings_quote="save this voice-over as her voice")
    assert validate.check_settings(state, 2, action) == []
    op = ManageOperation(**settings_op(action, {"1": str(sample.id)}))
    assert op.element_audio == str(sample.id)
    out, held = _run(state, op)
    assert (out["done"], out["failed"]) == (1, 0), held
    row = _one(db, user, "maya-voice")
    assert (row.category, row.asset_ids) == ("voice", [str(sample.id)])
    # By its id too; Audio 9 the chat has not is said before anything runs.
    out, _held = _run(state, _save(element_name="Voice two", element_category="voice", element_audio=str(sample.id)))
    assert out["done"] == 1 and _one(db, user, "voice-two").asset_ids == [str(sample.id)]
    assert ("library_file", "no_such_audio") in [(e["field"], e["code"]) for e in validate.check_settings(
        state, 1, ManageAction(kind="manage", op="save_element", element_name="V", element_category="voice",
                               library_file="9", settings_quote="save this voice-over as her voice"))]


def test_a_character_is_linked_to_its_voice_and_places_in_the_chat_and_undone(chat, db, user, r2):
    """"this is Anna's voice", "this place is Anna's" — the same save, its Undo puts the links back."""
    chat.send("link them", attachment_ids=[])
    state = _state(chat, user)
    _run(state, _save(element_name="Anna", element_text="a woman of 30", element_category="character"),
         _save(element_name="Anna voice", element_text="warm, low", element_category="voice"),
         _save(element_name="Kitchen", element_text="a small kitchen", element_category="location"))
    state["_turn_message"] = "link them"
    action = ManageAction(kind="manage", op="save_element", element="anna", element_voice="anna-voice",
                          settings_quote="link them")
    assert [e["code"] for e in validate.check_settings(state, 1, action)] == []
    out, held = _run(state, ManageOperation(**settings_op(action)))
    assert out["done"] == 1, held
    anna = _one(db, user, "anna")
    assert anna.voice_id == _one(db, user, "anna-voice").id
    _out, held = _run(state, _save(element="kitchen", element_characters=["anna"]))
    db.expire_all()
    assert _one(db, user, "anna").location_ids == [str(_one(db, user, "kitchen").id)]
    changes.undo(db, user, held["cards"][0]["setting"])
    db.expire_all()
    assert _one(db, user, "anna").location_ids == []
    _out, held = _run(state, _save(element="anna", element_voice=""))
    db.expire_all()
    assert _one(db, user, "anna").voice_id is None
    changes.undo(db, user, held["cards"][0]["setting"])
    db.expire_all()
    assert _one(db, user, "anna").voice_id == _one(db, user, "anna-voice").id
    # A link of the wrong kind is said, nothing changed.
    out, held = _run(state, _save(element="anna", element_voice="kitchen"))
    assert out["failed"] == 1
    db.expire_all()
    assert _one(db, user, "anna").voice_id == _one(db, user, "anna-voice").id


def test_a_prop_is_linked_to_its_character_in_the_chat_and_undone(chat, db, user, r2):
    """Clothes drawn for a hero are saved linked to it; "this coat is Anna's"; Undo puts links back."""
    chat.send("link them", attachment_ids=[])
    state = _state(chat, user)
    _run(state, _save(element_name="Anna", element_text="a woman of 30", element_category="character"),
         _save(element_name="Red coat", element_text="a red coat", element_category="prop", element_characters=["anna"]),
         _save(element_name="Glasses", element_text="round glasses", element_category="prop"))
    coat, glasses = _one(db, user, "red-coat"), _one(db, user, "glasses")
    assert _one(db, user, "anna").prop_ids == [str(coat.id)]
    state["_turn_message"] = "link them"
    action = ManageAction(kind="manage", op="save_element", element="anna", element_props=["red-coat", "glasses"],
                          settings_quote="link them")
    assert [e["code"] for e in validate.check_settings(state, 1, action)] == []
    _out, held = _run(state, ManageOperation(**settings_op(action)))
    db.expire_all()
    assert _one(db, user, "anna").prop_ids == [str(coat.id), str(glasses.id)]
    changes.undo(db, user, held["cards"][0]["setting"])
    db.expire_all()
    assert _one(db, user, "anna").prop_ids == [str(coat.id)]
