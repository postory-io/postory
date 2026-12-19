"""Elements images in a chat: named by ``@slug`` they become numbered chat photos,
reused while live, refused past the message's limit, skipped when gone, never taken by code unless
a plan names them; in the Generate image turn they are its references."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.agents.graph.agent_v2 import adapters
from app.agents.graph.agent_v2.actions import CreateAction
from app.agents.graph.agent_v2.apply_tool import BATCH_KEY
from app.agents.graph.pipeline import carousel, chat_photos, photo_notes, post_photos
from app.agents.graph.skill_format import _has_photos
from app.models.element import Element
from app.models.chat_attachment import ChatAttachment
from app.models.skill import Skill
from app.services.chat_attachments import registry
from app.services.images.models import IMAGE_MODELS
from tests.factories.adk_sessions import fake_adk, make_session_state  # noqa: F401
from tests.factories.credits import make_credit_purchase
from tests.integration.api.test_chat_attachments_library import library_file
from tests.integration.api.test_chat_photo_turns import (  # noqa: F401  (fixtures)
    _graph_dispatch,
    clear_slot,
    dispatched,
    photo,
    runner_writes_user_event,
    send,
)
from tests.integration.api.test_image_turns import generations, image
from tests.support.fakes.r2 import r2  # noqa: F401
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.unit.mcp._media_support import encoded

pytestmark = pytest.mark.integration

NANO = IMAGE_MODELS["google/gemini-nano-banana-3"]


def item(db, r2, user, slug, text="", images=1, size=(60, 40)):
    assets = [library_file(db, r2, user, encoded("PNG", (size[0] + i, size[1])), mime="image/png")
              for i in range(images)]
    row = Element(user_id=user.id, name=slug.title(), slug=slug, text=text, asset_ids=[str(a.id) for a in assets])
    db.add(row)
    db.commit()
    return row, assets


@pytest.fixture()
def chat(client, db, fake_adk, user, as_user, fake_redis, dispatched, r2):
    make_credit_purchase(db, user)
    sid = fake_adk.seed(user.id, state=make_session_state())

    def go(message="", ok=True, sid=sid, **body):
        clear_slot(user, sid)
        sent = send(client, sid, as_user, message=message, **body)
        if ok:
            assert sent.status_code == 200, sent.text
            runner_writes_user_event(fake_adk, user.id, sid, message)
        return sent

    return SimpleNamespace(
        sid=sid, send=go, state=lambda s=sid: fake_adk.raw_state(user.id, s),
        seed=lambda: fake_adk.seed(user.id, state=make_session_state()),
        bubbles=lambda: [m for m in client.get(f"/api/sessions/{sid}", headers=as_user).json()["messages"]
                         if m["type"] == "user"],
    )


def _numbers(state):
    return [(e["n"], (e.get("brand") or {}).get("slug")) for e in state[registry.REGISTRY_KEY]]


def test_a_named_image_is_a_numbered_photo_no_code_takes_on_its_own(chat, db, user, r2):
    item(db, r2, user, "logo")
    own = photo(db, user)
    chat.send("a post with this photo for @logo", attachment_ids=[own])
    state = chat.state()

    assert _numbers(state) == [(1, None), (2, "logo")]
    assert registry.turn_photos(state).sent == (own,)
    batch = {**state, BATCH_KEY: {"actions": [{"kind": "create"}]}}
    plain = CreateAction(kind="create", brief="x")
    assert adapters.turn_photos_for(batch, plain) == ([], [1])
    assert adapters.turn_photos_for(batch, plain.model_copy(update={"photos": [2]})) == ([2], [])
    assert post_photos.this_turn_numbers(state) == [1] and photo_notes.this_turn_ids(state) == [own]
    assert carousel.carousel_photos(state, SimpleNamespace(photos=[]))[0] == []  # one photo is no carousel
    assert carousel.carousel_photos(state, SimpleNamespace(photos=[1, 2]))[0] == [1, 2]
    assert photo_notes.newest_number(state) == 1
    facts = photo_notes.photos_facts(state)
    assert 'Photo 2 (@logo "Logo", elements, named in this message): not looked at yet.' in facts
    assert "This message sent photo 1:" in facts
    assert _has_photos(state)
    assert [e["n"] for e, _ in chat_photos.plan_reads(state, [])[0]] == [1]
    assert [e["n"] for e, _ in chat_photos.plan_reads(state, [2])[0]] == [1, 2]

    element_id = state[registry.REGISTRY_KEY][1]["id"]
    read = {photo_notes.NOTES_KEY: {element_id: {"summary": "a logo", "details": "a green leaf"}}}
    assert photo_notes.read_element_ids({**state, **read}) == {element_id}
    assert photo_notes.subject_photo_read({**state, **read}, []) is False
    assert photo_notes.subject_photo_read({**state, **read}, [2]) is True

    [bubble] = chat.bubbles()
    assert [(a["n"], a["element"]) for a in bubble["attachments"]] == [(1, None), (2, {"slug": "logo", "name": "Logo"})]


def test_with_a_element_photo_alone_the_turn_sent_none(chat, db, user, r2):
    item(db, r2, user, "logo")
    chat.send("@logo")
    state = chat.state()
    assert photo_notes._sent_now_line(state) == "" and photo_notes._turn_rules(state) == []
    assert photo_notes.newest_number(state) is None
    assert registry.this_turn_photos_line(state, "Logo") == ""


def test_a_live_photo_is_reused_and_a_removed_expired_or_other_chats_one_is_not(chat, db, user, r2):
    _logo, [asset] = item(db, r2, user, "logo")
    chat.send("use @logo")
    chat.send("use @logo")
    assert _numbers(chat.state()) == [(1, "logo")]
    assert chat.state()[registry.TURN_META_KEY][registry.ELEMENT_PHOTOS_KEY][0]["new"] is False

    # The user deleted it: a new photo, a new number, the tombstone stays.
    first = chat.state()[registry.REGISTRY_KEY][0]["id"]
    chat.state()[registry.REMOVED_KEY] = [first]
    db.query(ChatAttachment).filter(ChatAttachment.id == first).update({"status": "removed"})
    db.commit()
    chat.send("use @logo")
    assert _numbers(chat.state()) == [(1, "logo"), (2, "logo")]

    second = chat.state()[registry.REGISTRY_KEY][1]["id"]
    db.query(ChatAttachment).filter(ChatAttachment.id == second).update(
        {"expires_at": datetime.now(timezone.utc) - timedelta(days=1)})
    db.commit()
    chat.send("use @logo")
    assert _numbers(chat.state())[-1] == (3, "logo")

    other = chat.seed()
    chat.send("use @logo", sid=other)
    assert _numbers(chat.state(other)) == [(1, "logo")]
    assert db.query(ChatAttachment).filter(ChatAttachment.source_asset_id == asset.id).count() == 4


def test_the_file_the_user_sent_too_is_that_photo(chat, client, as_user, db, user, r2):
    _logo, [asset] = item(db, r2, user, "logo")
    sent = client.post("/api/chat-attachments/from-library", headers=as_user, json={"asset_id": str(asset.id)}).json()
    chat.send("put @logo on a post", attachment_ids=[sent["id"]])
    state = chat.state()
    assert _numbers(state) == [(1, None)]
    assert post_photos.this_turn_numbers(state) == [1]  # an ordinary photo, as today
    assert "Photo 1 (SENT NOW with this message) (newest) (@logo" in photo_notes.photos_facts(state)


def test_over_ten_photos_the_message_is_refused_whole(chat, db, user, r2):
    item(db, r2, user, "pack", images=2)
    sent = [photo(db, user) for _ in range(9)]
    refused = chat.send("use @pack", ok=False, attachment_ids=sent)
    assert refused.status_code == 422, refused.text
    body = refused.json()
    assert (body["code"], body["limit"], body["count"]) == ("element_too_many_photos", 10, 11)
    assert registry.REGISTRY_KEY not in chat.state()
    assert db.query(ChatAttachment).filter(ChatAttachment.source_asset_id.isnot(None)).count() == 0
    chat.send("use @pack", attachment_ids=sent[:8])
    assert len(chat.state()[registry.REGISTRY_KEY]) == 10


def test_an_unavailable_file_is_skipped_and_the_agent_told(chat, db, user, r2, dispatched):
    _logo, [gone, kept] = item(db, r2, user, "logo", images=2)
    gone.deleted_at = datetime.now(timezone.utc)
    _menu, [bad] = item(db, r2, user, "menu", text="Tea 3, coffee 4")
    bad.r2_key = f"{user.id}/library/no-such-object.png"
    db.commit()
    chat.send("@logo and @menu")
    state = chat.state()
    assert _numbers(state) == [(1, "logo")]
    assert state[registry.REGISTRY_KEY][0]["source_asset_id"] == str(kept.id)
    facts = photo_notes.photos_facts(state)
    assert 'an image of @logo "Logo", @menu "Menu" (its @name and saved name) is not available' in facts
    assert dispatched[-1]["args"][2] == "Logo and Tea 3, coffee 4"  # the words stand in the message


def test_a_skills_image_is_attached_once_per_chat(chat, db, user, r2):
    item(db, r2, user, "mood")
    skill = Skill(user_id=user.id, name="S", slug="s-skill", description="", instructions="Look like @mood",
                  kind="general")
    db.add(skill)
    db.commit()
    chat.send("one", skill_ids=[str(skill.id)])
    facts = photo_notes.photos_facts(chat.state())
    assert 'Photo 1 (@mood "Mood", elements, named in a skill of this message)' in facts
    chat.send("two", skill_ids=[str(skill.id)])
    assert _numbers(chat.state()) == [(1, "mood")] and not _has_photos(chat.state())
    assert [[a["n"] for a in m["attachments"] or []] for m in chat.bubbles()] == [[1], []]


# ─── the Generate image turn ──────────────────────────────────────────────────


def _draw(chat, ok=True, **over):
    body = image(**over)
    return chat.send(body["prompt"], ok=ok, intent="generate_image", image=body)


def test_an_image_turn_draws_from_own_bases_then_element_then_examples(chat, db, user, r2):
    item(db, r2, user, "logo", size=(100, 100))
    own, example = photo(db, user), photo(db, user)
    _draw(chat, prompt="Put @logo, on it for $50", aspect="match", references=[
        {"kind": "chat_photo", "id": example, "role": "example"}, {"kind": "chat_photo", "id": own}])
    [row] = generations(db, user)
    [brand] = [e for e in chat.state()[registry.REGISTRY_KEY] if e.get("brand")]
    assert [(r["id"], r.get("role")) for r in row.references] == [(own, None), (brand["id"], None), (example, "example")]
    assert row.prompt == "Put Logo (reference image 2), on it for $50"
    assert row.aspect == NANO.resolve_match(40, 30)  # the own base's shape
    assert row.price_credits == NANO.price_credits_for(3)
    assert db.get(ChatAttachment, brand["id"]).session_id == chat.sid

    # The same item again: the photo is reused.
    _draw(chat, prompt="@logo alone", aspect="match")
    row = next(g for g in generations(db, user) if g.prompt.endswith("alone"))
    assert row.references == [{"kind": "chat_photo", "id": brand["id"]}]
    assert row.prompt == "Logo (reference image 1) alone" and row.aspect == NANO.resolve_match(100, 100)
    assert len([e for e in chat.state()[registry.REGISTRY_KEY] if e.get("brand")]) == 1


def test_match_takes_the_own_example_before_a_element_base(chat, db, user, r2):
    item(db, r2, user, "logo", text="green wordmark", size=(100, 100))
    example = photo(db, user)
    _draw(chat, prompt="Draw @logo", aspect="match", references=[
        {"kind": "chat_photo", "id": example, "role": "example"}])
    [row] = generations(db, user)
    assert row.prompt == "Draw Logo (reference image 1; green wordmark)"
    assert [r.get("role") for r in row.references] == [None, "example"]
    assert row.aspect == NANO.resolve_match(40, 30)


def test_a_photo_picked_and_named_is_one_reference(chat, client, as_user, db, user, r2):
    _logo, [asset] = item(db, r2, user, "logo")
    picked = client.post("/api/chat-attachments/from-library", headers=as_user, json={"asset_id": str(asset.id)}).json()
    _draw(chat, prompt="Draw @logo", references=[{"kind": "chat_photo", "id": picked["id"]}])
    [row] = generations(db, user)
    assert row.references == [{"kind": "chat_photo", "id": picked["id"]}]
    assert row.prompt == "Draw Logo (reference image 1)"


def test_over_three_references_is_refused_before_anything_is_made(chat, db, user, r2):
    item(db, r2, user, "pack", images=3)
    own = photo(db, user)
    refused = _draw(chat, ok=False, prompt="Draw @pack", references=[{"kind": "chat_photo", "id": own}])
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "too_many_references"
    assert generations(db, user) == []
    assert db.query(ChatAttachment).filter(ChatAttachment.source_asset_id.isnot(None)).count() == 0
    _draw(chat, prompt="Draw @pack")
    assert generations(db, user)[0].prompt == "Draw Pack (reference images 1, 2, 3)"


def test_an_image_turn_whose_items_file_is_gone_draws_by_its_name(chat, db, user, r2):
    _logo, [asset] = item(db, r2, user, "logo")
    asset.deleted_at = datetime.now(timezone.utc)
    db.commit()
    _draw(chat, prompt="Draw @logo")
    [row] = generations(db, user)
    assert (row.prompt, row.references) == ("Draw Logo", [])
    assert row.price_credits == NANO.price_credits_for(0)
