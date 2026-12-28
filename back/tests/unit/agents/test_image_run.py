"""The chat's image turn: the
graph node draws the generation ``dispatch_turn`` asked for, numbers the chat photo it
became (``generated``, its prompt the agent's note — never a vision read), puts it on
the target post (in place of an old image with replace) or leaves it in the chat with a
coded reason, logs one ``image`` card and bills no chat credits; the rescue writes the
card a stopped turn never logged; a late result is numbered by the next turn.

``generate.call_provider`` is patched and R2 is a dict; no network, no model."""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

from app.agents.graph.pipeline import photo_notes
from app.agents.graph.pipeline.chat_photos import plan_reads
from app.agents.graph.pipeline.image_run import image_run_node
from app.agents.shared.constants import (
    ACTION_CARDS_LOG_KEY, GENERATE_IMAGE_INTENT, TURN_IMAGE_KEY, TURN_INTENT_KEY,
)
from app.models.chat_attachment import ChatAttachment
from app.models.image_generation import ImageGeneration
from app.models.media_asset import MediaAsset
from app.models.post_media import PostMedia
from app.schemas.session import ActionCard, ImageTurnRequest
from app.services.chat_attachments import registry
from app.services.chat_attachments.binding import turn_photos_delta
from app.services.images import chat_turn, generate
from app.services.images.models import IMAGE_MODELS
from tests.factories import make_credit_purchase, make_post, make_post_media, make_user
from tests.factories.adk_sessions import make_session_post
from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._media_support import encoded, store  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

SID = "chat-img-1"
NANO = IMAGE_MODELS["google/gemini-nano-banana-3"]


@pytest.fixture()
def provider(monkeypatch):
    state = {"result": generate.ProviderImage(data=encoded("PNG", (64, 80)), cost_usd=Decimal("0.0391")),
             "calls": 0}

    def fake(prompt, model, aspect, *, images=(), **kw):
        state["calls"] += 1
        if isinstance(state["result"], Exception):
            raise state["result"]
        return state["result"]

    monkeypatch.setattr(generate, "call_provider", fake)
    return state


def _user(db):
    user = make_user(db)
    make_credit_purchase(db, user, credits=500)
    return user


def _state(user, posts=(), **extra) -> dict:
    return {"_user_id": str(user.id), "_session_id": SID, "posts": list(posts),
            TURN_INTENT_KEY: GENERATE_IMAGE_INTENT, **extra}


def _ask(db, user, state, *, target=None, replace=None, prompt="a lighthouse at dusk", references=(),
         **extra) -> dict:
    image = ImageTurnRequest(
        prompt=prompt, model=NANO.id, aspect="1:1", idempotency_key=uuid.uuid4(),
        target=target or {"kind": "chat"}, replace_media_id=replace, references=list(references), **extra,
    )
    row, created, bases = chat_turn.request(db, user, SID, state, image)
    assert created
    if bases:  # dispatch_turn numbers the turn's base photos in the registry
        state[registry.REGISTRY_KEY] = turn_photos_delta(state, [], None, bases)[registry.REGISTRY_KEY]
    state[TURN_IMAGE_KEY] = chat_turn.turn_state(row, image)
    return state[TURN_IMAGE_KEY]


def _run(state) -> list:
    async def go():
        return [event async for event in image_run_node(FakeCtx(state=state), None)]

    return asyncio.run(go())


def _text(event) -> str:
    message = event.message
    return message if isinstance(message, str) else message.parts[0].text


def _card(state) -> dict:
    [entry] = state[ACTION_CARDS_LOG_KEY]
    [card] = entry["cards"]
    ActionCard.model_validate(card)  # the contract's shape
    return card


def _media(db, post_id) -> list[PostMedia]:
    db.expire_all()
    return db.query(PostMedia).filter(PostMedia.post_id == uuid.UUID(str(post_id)),
                                      PostMedia.status == "uploaded").order_by(PostMedia.position).all()


# ─── the node ─────────────────────────────────────────────────────────────────
def test_a_redraws_reply_is_in_the_chats_language(db, provider, store, monkeypatch):
    """The card's redraw answered a Ukrainian chat in English."""
    from app.agents.graph import reply_language

    async def translated(language, text, usable):
        return f"{language}: {text}"

    monkeypatch.setattr(reply_language, "_translate", translated)
    monkeypatch.setattr(reply_language, "_cached", AsyncMock(return_value=None))
    monkeypatch.setattr(reply_language, "_remember", AsyncMock())
    user = _user(db)
    state = _state(user, **{reply_language.REPLY_LANGUAGE_KEY: "Ukrainian"})
    _ask(db, user, state)
    assert _text(_run(state)[-1]).startswith("Ukrainian: Here's your image — photo 1.")


def test_a_generated_photo_is_known_by_its_prompt_and_never_vision_read(db, provider, store):
    user = _user(db)
    state = _state(user)
    _ask(db, user, state)
    _run(state)
    entry = state[registry.REGISTRY_KEY][0]

    # A later turn: the reader is not sent the generated photo, the agent knows its prompt.
    state["_turn_meta"] = {}
    targets, _status = plan_reads(state, [])
    assert targets == []
    note = photo_notes.notes(state)[entry["id"]]
    assert note["summary"] == "An AI image made in this chat from the prompt: a lighthouse at dusk"
    assert "a lighthouse at dusk" in photo_notes.photos_router_lines(state)
    # Asked to look again, it is read like any photo.
    assert [e["id"] for e, _focus in plan_reads(state, [1])[0]] == [entry["id"]]


def test_an_image_for_a_post_goes_on_it_and_bumps_its_media(db, provider, store):
    user = _user(db)
    posts = [make_session_post(id="p1"), make_session_post(id="p2")]
    state = _state(user, posts)
    _ask(db, user, state, target={"kind": "post", "post_id": "p2"})

    events = _run(state)

    card = _card(state)
    board = {p["id"]: p for p in state["posts"]}
    assert board["p2"]["db_post_id"] and board["p2"]["media_rev"] == 1 and not board["p1"].get("db_post_id")
    [media] = _media(db, board["p2"]["db_post_id"])
    assert card["placed"] == {"session_post_id": "p2", "number": 2, "media_id": str(media.id),
                              "replaced_media_id": None, "part": None}
    assert card["reason_code"] is None and media.file_name.startswith("chat-photo-1-")
    assert _text(events[-1]) == "Here's your image — photo 1. Added it to post 2."


def test_an_image_for_a_thread_says_it_went_on_its_first_part(db, provider, store):
    line = "Here's your image — photo 1. Added it to post 2 (first part)."
    user = _user(db)
    posts = [make_session_post(id="p1"), make_session_post(id="p2", parts=["one", "two", "three"], is_thread=True)]
    state = _state(user, posts)
    _ask(db, user, state, target={"kind": "post", "post_id": "p2"})

    events = _run(state)

    assert _card(state)["placed"]["part"] == 1
    assert _text(events[-1]) == line


def test_a_replace_on_a_later_part_of_a_thread_names_that_part():
    from app.agents.graph.pipeline.image_run import reply_line

    card = {"generation": {"status": "succeeded"}, "photo_n": 3,
            "placed": {"session_post_id": "p1", "number": 1, "replaced_media_id": "m", "part": 2}}
    assert reply_line(card) == "Here's your image — photo 3. It took the earlier image's place on post 1 (part 2)."


def test_replace_takes_the_old_images_place_on_the_post(db, provider, store, monkeypatch):
    user = _user(db)
    shadow = make_post(db, user, content="x", status="session_shadow")
    first = make_post_media(db, shadow, position=0)
    old = make_post_media(db, shadow, position=1)
    last = make_post_media(db, shadow, position=2)
    kept = MediaAsset(user_id=user.id, r2_key=f"{user.id}/library/old.jpg", public_url="http://media/library/old.jpg",
                      media_type="image", mime_type="image/jpeg", file_size=10, file_name="old.jpg")
    db.add(kept)
    db.flush()
    old.asset_id = kept.id
    db.commit()
    store["objects"][old.r2_key] = 10
    base = encoded("JPEG", (40, 30))
    monkeypatch.setattr("app.services.r2_storage.read_range", lambda key, start, length, bucket=None: base[start:start + length])
    old_id, first_id, last_id = old.id, first.id, last.id
    post = make_session_post(id="p1", db_post_id=str(shadow.id))
    state = _state(user, [post])
    # No upload quota on our own copy of a stored image.
    monkeypatch.setattr("app.services.chat_attachments.library.check_upload_quota",
                        lambda *a, **k: pytest.fail("the base copy is no upload"))
    # Redrawn from the image it replaces (uploaded to the post, no chat photo): the base is
    # sent as a chat photo of this chat, copied from it, so the replace leaves it alive.
    turn = _ask(db, user, state, target={"kind": "post", "post_id": "p1"}, replace=old_id,
                references=[{"kind": "post_media", "id": str(old_id)}])

    row = db.get(ImageGeneration, uuid.UUID(turn["generation_id"]))
    [base_entry] = registry.registry(state)
    assert row.references == [{"kind": "chat_photo", "id": base_entry["id"]}]
    assert row.price_credits == NANO.price_credits_for(1) and turn["replace_media_id"] == str(old_id)
    assert (base_entry["n"], base_entry["source_media_id"]) == (1, str(old_id))
    photo = db.get(ChatAttachment, uuid.UUID(base_entry["id"]))
    assert (photo.session_id, photo.status, photo.source_asset_id) == (SID, "uploaded", kept.id)

    events = _run(state)

    card = _card(state)
    assert card["generation"]["status"] == "succeeded", card
    media = _media(db, shadow.id)
    assert [m.id for m in media][0] == first_id and media[2].id == last_id
    assert media[1].id == uuid.UUID(card["placed"]["media_id"]) and len(media) == 3
    assert card["placed"]["replaced_media_id"] == str(old_id)
    assert db.get(PostMedia, old_id) is None
    assert [(r["kind"], r["n"], r["url"]) for r in card["references"]] == [("chat_photo", 1, photo.public_url)]
    assert _text(events[-1]) == "Here's your image — photo 2. It took the earlier image's place on post 1."
    # The result's Regenerate (its card's references, the new image replaced) is accepted.
    state.pop(ACTION_CARDS_LOG_KEY)
    again = _ask(db, user, state, target={"kind": "post", "post_id": "p1"},
                 replace=uuid.UUID(card["placed"]["media_id"]),
                 references=[{"kind": r["kind"], "id": r["id"]} for r in card["references"]])
    assert db.get(ImageGeneration, uuid.UUID(again["generation_id"])).references == row.references
    _run(state)
    assert _card(state)["generation"]["status"] == "succeeded"


def test_a_post_image_named_again_reuses_its_chat_photo_and_a_copy_is_its_photo(db, provider, store, monkeypatch):
    """One chat photo per post image per chat: asked again from the same image, the photo
    made the first time is sent (registry ``source_media_id``); a post's copy of a chat
    photo is that photo, no copy made; the same press twice makes no second photo."""
    from app.services.chat_attachments.attach import photo_key

    user = _user(db)
    shadow = make_post(db, user, content="x", status="session_shadow")
    uploaded = make_post_media(db, shadow, position=0)
    chat_photo = uuid.uuid4()
    db.add(ChatAttachment(
        id=chat_photo, user_id=user.id, r2_key=f"{user.id}/chat/{chat_photo}.jpg", incoming_key="i",
        public_url="http://media/p.jpg", mime_type="image/jpeg", file_size=10, width=40, height=30,
        status="uploaded", session_id=SID,
    ))
    copy = make_post_media(db, shadow, position=1, file_name=f"chat-photo-1-{photo_key(chat_photo)}.jpg")
    db.commit()
    store["objects"][uploaded.r2_key] = 10
    base = encoded("JPEG", (40, 30))
    monkeypatch.setattr("app.services.r2_storage.read_range", lambda key, start, length, bucket=None: base[start:start + length])
    uploaded_id, copy_id = uploaded.id, copy.id
    state = _state(user, [make_session_post(id="p1", db_post_id=str(shadow.id))],
                   chat_photos=[{"n": 1, "id": str(chat_photo), "url": "http://media/p.jpg", "r2_key": "k"}])
    photos = lambda: db.query(ChatAttachment).filter(ChatAttachment.user_id == user.id).count()  # noqa: E731

    first = _ask(db, user, state, references=[{"kind": "post_media", "id": str(uploaded_id)}])
    made = registry.registry(state)[-1]
    assert (made["n"], made["source_media_id"]) == (2, str(uploaded_id)) and photos() == 2
    second = _ask(db, user, state, references=[{"kind": "post_media", "id": str(uploaded_id)},
                                               {"kind": "post_media", "id": str(copy_id)}])
    refs = lambda turn: db.get(ImageGeneration, uuid.UUID(turn["generation_id"])).references  # noqa: E731
    assert refs(first) == [{"kind": "chat_photo", "id": made["id"]}]
    assert refs(second) == [{"kind": "chat_photo", "id": made["id"]}, {"kind": "chat_photo", "id": str(chat_photo)}]
    assert photos() == 2 and len(registry.registry(state)) == 2
    # The same press again answers its row and copies nothing.
    image = ImageTurnRequest(prompt="x", model=NANO.id, aspect="1:1", idempotency_key=uuid.uuid4(),
                             target={"kind": "chat"}, references=[{"kind": "post_media", "id": str(uploaded_id)}])
    other = dict(state, chat_photos=[])
    row, created, bases = chat_turn.request(db, user, SID, other, image)
    assert created and len(bases) == 1 and photos() == 3
    again = chat_turn.request(db, user, SID, other, image)
    assert again[0].id == row.id and again[1:] == (False, []) and photos() == 3


def test_the_turns_base_photos_are_numbered_after_its_sent_ones_and_not_sent():
    sent = ChatAttachment(id=uuid.uuid4(), public_url="s", width=1, height=1, mime_type="image/jpeg", r2_key="s")
    based = ChatAttachment(id=uuid.uuid4(), public_url="b", width=1, height=1, mime_type="image/jpeg", r2_key="b")
    state = {"chat_photos": [{"n": 1, "id": str(uuid.uuid4())}]}

    delta = turn_photos_delta(state, [sent], "t1", [(based, "m1")])

    entries = delta[registry.REGISTRY_KEY][1:]
    assert [(e["n"], e["id"], e.get("source_media_id")) for e in entries] == [
        (2, str(sent.id), None), (3, str(based.id), "m1")]
    assert delta[registry.PENDING_TURN_META_KEY] == {"photos": [str(sent.id)], "client_turn_id": "t1"}


def test_replacing_a_copy_of_a_chat_photo_names_that_photo_and_sends_it_once(db, provider, store, monkeypatch):
    """A chat photo put on a post after its turn ("Write a post for this image"), then
    redrawn in place: the placement keeps the replaced copy's photo key (its card reads
    "replaced on post 1"), and the photo named beside its copy is sent once, as the chat
    photo — it outlives the replace, so the result's Regenerate keeps its base."""
    from app.models.chat_attachment import ChatAttachment
    from app.services.chat_attachments.attach import photo_key

    user = _user(db)
    shadow = make_post(db, user, content="x", status="session_shadow")
    chat_photo = uuid.uuid4()
    db.add(ChatAttachment(
        id=chat_photo, user_id=user.id, r2_key=f"{user.id}/chat/{chat_photo}.jpg", incoming_key="i",
        public_url="http://media/p.jpg", mime_type="image/jpeg", file_size=10, width=40, height=30,
        status="uploaded", session_id=SID,
    ))
    copy = make_post_media(db, shadow, position=0, file_name=f"chat-photo-1-{photo_key(chat_photo)}.jpg")
    db.commit()
    store["objects"][copy.r2_key] = 10
    base = encoded("JPEG", (40, 30))
    monkeypatch.setattr("app.services.r2_storage.read_range", lambda key, start, length, bucket=None: base[start:start + length])
    copy_id = copy.id
    state = _state(user, [make_session_post(id="p1", db_post_id=str(shadow.id))])
    turn = _ask(db, user, state, target={"kind": "post", "post_id": "p1"}, replace=copy_id,
                references=[{"kind": "chat_photo", "id": str(chat_photo)}, {"kind": "post_media", "id": str(copy_id)}])

    row = db.get(ImageGeneration, uuid.UUID(turn["generation_id"]))
    assert row.references == [{"kind": "chat_photo", "id": str(chat_photo)}]
    assert row.price_credits == NANO.price_credits_for(1)
    # Named the other way round: still the chat photo.
    beside = _ask(db, user, dict(state), references=[{"kind": "post_media", "id": str(copy_id)},
                                                     {"kind": "chat_photo", "id": str(chat_photo)}])
    assert db.get(ImageGeneration, uuid.UUID(beside["generation_id"])).references == [
        {"kind": "chat_photo", "id": str(chat_photo)}]
    _run(state)
    card = _card(state)
    placed = card["placed"]
    assert placed["replaced_media_id"] == str(copy_id) and placed["replaced_photo_key"] == photo_key(chat_photo)
    # The copy is gone; the result's base is still there: a Regenerate of it is accepted.
    assert db.get(PostMedia, copy_id) is None
    again = _ask(db, user, dict(state), target={"kind": "post", "post_id": "p1"},
                 replace=uuid.UUID(placed["media_id"]),
                 references=[{"kind": r["kind"], "id": r["id"]} for r in card["references"]])
    assert db.get(ImageGeneration, uuid.UUID(again["generation_id"])).references == [
        {"kind": "chat_photo", "id": str(chat_photo)}]


def test_replace_on_a_full_post_still_swaps(db, provider, store):
    user = _user(db)
    shadow = make_post(db, user, content="x", status="session_shadow")
    held = [make_post_media(db, shadow, position=i).id for i in range(20)]
    db.commit()
    state = _state(user, [make_session_post(id="p1", db_post_id=str(shadow.id))])
    _ask(db, user, state, target={"kind": "post", "post_id": "p1"}, replace=held[3])
    _run(state)
    assert _card(state)["placed"]["replaced_media_id"] == str(held[3])
    assert len(_media(db, shadow.id)) == 20


@pytest.mark.parametrize("media_type", ["image", "video"])
def test_a_post_with_no_room_is_refused_before_the_draw(db, provider, store, media_type):
    # Full, or a mix X refuses: nothing drawn, nothing charged.
    from app.services.coded_http_error import CodedHTTPException

    user = _user(db)
    shadow = make_post(db, user, content="x", status="session_shadow")
    for i in range(20 if media_type == "image" else 1):
        make_post_media(db, shadow, position=i, media_type=media_type)
    db.commit()
    state = _state(user, [make_session_post(id="p1", db_post_id=str(shadow.id))])
    with pytest.raises(CodedHTTPException) as refused:
        _ask(db, user, state, target={"kind": "post", "post_id": "p1"})
    assert refused.value.status_code == 422 and refused.value.code == chat_turn.POST_NO_ROOM
    assert db.query(ImageGeneration).filter(ImageGeneration.user_id == user.id).count() == 0
    assert provider["calls"] == 0


@pytest.mark.parametrize("media_type, reason", [("image", "post_full"), ("video", "media_mix")])
def test_a_post_that_cannot_take_it_leaves_it_in_the_chat(db, provider, store, media_type, reason):
    # The post filled up while the image was drawing: it stays in the chat.
    user = _user(db)
    shadow = make_post(db, user, content="x", status="session_shadow")
    db.commit()
    state = _state(user, [make_session_post(id="p1", db_post_id=str(shadow.id))])
    _ask(db, user, state, target={"kind": "post", "post_id": "p1"})
    for i in range(20 if media_type == "image" else 1):
        make_post_media(db, shadow, position=i, media_type=media_type)
    db.commit()

    events = _run(state)

    card = _card(state)
    assert card["placed"] is None and card["reason_code"] == reason
    assert card["generation"]["status"] == "succeeded" and state[registry.REGISTRY_KEY][0]["n"] == 1
    assert "stays here" in _text(events[-1]) and "Post 1" in _text(events[-1])


def test_a_post_gone_from_the_board_while_drawing_leaves_it_in_the_chat(db, provider, store):
    user = _user(db)
    state = _state(user, [make_session_post(id="p1")])
    _ask(db, user, state, target={"kind": "post", "post_id": "p1"})
    state["posts"] = []
    _run(state)
    assert _card(state)["reason_code"] == "post_gone"


@pytest.mark.parametrize("replacing", [False, True])
def test_an_image_for_a_post_that_went_out_goes_on_a_new_draft_copying_it(db, provider, store, replacing):
    """A redraw for post 1, published, read "That post is no longer here" and
    stayed in the chat. Now a new draft copying post 1 takes it — a full one made room: the
    copy of the image it redraws gives its place, else its last image comes off."""
    from app.models.post import Post

    user = _user(db)
    sent = make_post(db, user, content="went out", status="published")
    held = [make_post_media(db, sent, position=i) for i in range(20)]
    for m in held:
        store["objects"][m.r2_key] = 3
    db.commit()
    state = _state(user, [make_session_post(id="p1", saved_draft_id=str(sent.id), content_platform="x")])
    _ask(db, user, state, target={"kind": "post", "post_id": "p1"}, replace=held[1].id if replacing else None)

    events = _run(state)

    assert _text(events[-1]) == ("Here's your image — photo 1. Post 1 is already published, so I made post 2 "
                                 "— a draft with this image.")
    p1, p2 = state["posts"]
    assert p1["id"] == "p1" and p1.get("media_rev") is None
    card = _card(state)
    assert card["placed"]["session_post_id"] == p2["id"] and card["placed"]["number"] == 2
    copy = db.get(Post, uuid.UUID(p2["saved_draft_id"]))
    assert copy.status == "draft" and copy.content == "went out"
    names = [m.file_name for m in _media(db, copy.id)]
    kept = [held[0], *held[2:]] if replacing else held[:19]
    assert len(names) == 20 and [n for n in names if not n.startswith("chat-photo-")] == [m.file_name for m in kept]
    if replacing:  # in the redrawn image's place
        assert names[1].startswith("chat-photo-1-")
    assert len(_media(db, sent.id)) == 20  # post 1 is untouched


def test_a_failed_generation_is_a_card_with_its_code_and_no_photo(db, provider, store):
    user = _user(db)
    state = _state(user)
    _ask(db, user, state)
    provider["result"] = generate.ImageFailure("refused_by_provider")

    events = _run(state)

    card = _card(state)
    assert card["generation"]["status"] == "failed" and card["generation"]["error_code"] == "refused_by_provider"
    assert card["generation"]["credits_charged"] == 0 and card["chat_photo_id"] is None
    assert registry.REGISTRY_KEY not in state and state["_noop"] is True
    assert _text(events[-1]) == "The image couldn't be made: the model refused this request."


def test_the_line_is_english_in_any_chat(db, provider, store):
    # English only for now: one line, whatever the chat's locale.
    user = _user(db)
    state = _state(user, _ui_locale="uk")
    _ask(db, user, state)
    assert _text(_run(state)[-1]) == "Here's your image — photo 1. It's in this chat and your media library."


# ─── a stopped turn ───────────────────────────────────────────────────────────
def test_a_stop_before_drawing_cancels_it_and_logs_its_card(db, provider, store):
    user = _user(db)
    state = _state(user)
    turn = _ask(db, user, state)

    result = chat_turn.rescue(str(user.id), state, turn)

    db.expire_all()
    row = db.get(ImageGeneration, uuid.UUID(turn["generation_id"]))
    assert (row.status, row.error_code) == ("failed", "cancelled")
    assert result.card["generation"]["error_code"] == "cancelled" and result.entry is None
    assert provider["calls"] == 0


def test_a_turn_stopped_before_its_draw_starts_never_draws(db, provider, store, monkeypatch):
    """The graph reads the Stop every half second; a draw it had not
    started by then still ran and charged. The run reads the flag itself first."""
    from app.agents.shared.constants import TURN_RECORD_KEY

    monkeypatch.setattr("app.services.task_redis.is_task_cancelled", lambda task_id: task_id == "t-stopped")
    user = _user(db)
    state = _state(user, **{TURN_RECORD_KEY: {"task_id": "t-stopped"}})
    turn = _ask(db, user, state)

    assert chat_turn.run(turn["generation_id"], None, None, stopped=chat_turn.stop_asked(state)) == "cancelled"

    db.expire_all()
    row = db.get(ImageGeneration, uuid.UUID(turn["generation_id"]))
    assert (row.status, row.error_code, float(row.credits_charged or 0)) == ("failed", "cancelled", 0.0)
    assert provider["calls"] == 0
    assert chat_turn.stop_asked({**state, TURN_RECORD_KEY: {"task_id": "t-live"}})() is False


def test_a_stop_after_the_image_was_made_numbers_it_and_keeps_it_in_the_chat(db, provider, store):
    # A stopped turn never changes its post: numbered, charged, in the chat.
    user = _user(db)
    state = _state(user, [make_session_post(id="p1")])
    turn = _ask(db, user, state, target={"kind": "post", "post_id": "p1"})
    assert chat_turn.run(turn["generation_id"]) == "succeeded"

    result = chat_turn.rescue(str(user.id), state, turn)

    assert result.entry["n"] == 1 and result.entry["generated"]
    assert result.card["placed"] is None and result.card["reason_code"] == "stopped" and result.post is None


def test_the_rescue_line_and_delta_for_a_made_image(db, provider, store):
    from app.services.agent_run_rescue import _rescue_image, format_rescue_message
    from app.agents.graph.pipeline.image_run import reply_line

    user = _user(db)
    state = _state(user)
    turn = _ask(db, user, state)
    assert chat_turn.run(turn["generation_id"]) == "succeeded"
    delta: dict = {}

    finished = asyncio.run(_rescue_image(user.id, state, delta))

    assert delta[registry.REGISTRY_KEY][0]["n"] == 1 and delta[ACTION_CARDS_LOG_KEY][0]["cards"][0]["photo_n"] == 1
    line = format_rescue_message("cancelled", {}, "en", None, reply_line(finished.card))
    assert line == "Stopped. Here's your image — photo 1. It's in this chat and your media library."
    # Logged once: a second rescue owes nothing.
    assert asyncio.run(_rescue_image(user.id, {**state, **delta}, {})) is None


def test_a_stopped_draw_keeps_the_post_it_was_for(db, provider, store):
    from app.services.agent_run_rescue import _rescue_image

    user = _user(db)
    state = _state(user, [make_session_post(id="p1")])
    turn = _ask(db, user, state, target={"kind": "post", "post_id": "p1"})
    db.query(ImageGeneration).filter(ImageGeneration.id == uuid.UUID(turn["generation_id"])).update(
        {"status": "running"})
    db.commit()
    delta: dict = {}
    closing = {"reason": "cancelled", "failure": None, "language": "en"}
    asyncio.run(_rescue_image(user.id, state, delta, closing))
    assert delta[ACTION_CARDS_LOG_KEY][0]["cards"][0]["closing"] == {**closing, "target_post_id": "p1"}


def test_a_still_drawing_image_is_numbered_by_the_next_turn(db, provider, store):
    user = _user(db)
    state = _state(user)
    turn = _ask(db, user, state)
    db.query(ImageGeneration).filter(ImageGeneration.id == uuid.UUID(turn["generation_id"])).update(
        {"status": "running"})
    db.commit()

    result = chat_turn.rescue(str(user.id), state, turn)
    assert result.card["generation"]["status"] == "running" and result.card["reason_code"] == "stopped"
    # The rescue leaves its headline on the card: the GET words the message anew once it is made.
    from app.services.agent_run_rescue import _rescue_image

    delta: dict = {}
    closing = {"reason": "cancelled", "failure": None, "language": "uk"}
    asyncio.run(_rescue_image(user.id, state, delta, closing))
    assert delta[ACTION_CARDS_LOG_KEY][0]["cards"][0]["closing"] == {**closing, "target_post_id": None}
    state[ACTION_CARDS_LOG_KEY] = [{"ts": 1.0, "cards": [result.card]}]
    assert chat_turn.late(db, user.id, SID, state).delta(state) == {}  # still drawing

    # The thread finishes after the Stop.
    db.query(ImageGeneration).filter(ImageGeneration.id == uuid.UUID(turn["generation_id"])).update(
        {"status": "queued"})
    db.commit()
    assert chat_turn.run(turn["generation_id"]) == "succeeded"
    [entry] = chat_turn.late(db, user.id, SID, state).entries
    assert entry["n"] == 1 and entry["generated"]
    assert chat_turn.late(db, user.id, SID, {**state, registry.REGISTRY_KEY: [entry]}).entries == []


def test_a_late_image_shows_at_once_the_number_the_next_send_writes(db, provider, store, fake_redis):
    """A photo drawn after its turn's Stop had no number on its card until
    the next send, so "Write a post for photo {n}" went out blank. The GET numbers it as
    that send will — also when the send carries a new upload (the late photo comes first)."""
    from app.services.sessions.chat import _adopt_late_images
    from app.services.sessions.image_offers import IMAGE_KEY, read_image_offers

    user = _user(db)
    state = _state(user)
    first = _ask(db, user, state)
    assert chat_turn.run(first["generation_id"]) == "succeeded"
    made = chat_turn.finish(str(user.id), state, first)
    state[registry.REGISTRY_KEY] = [made.entry]
    turn = _ask(db, user, state, prompt="a lighthouse at night")
    gen_id = uuid.UUID(turn["generation_id"])
    db.query(ImageGeneration).filter(ImageGeneration.id == gen_id).update({"status": "running"})
    db.commit()
    stopped = chat_turn.rescue(str(user.id), state, turn)
    state[ACTION_CARDS_LOG_KEY] = [{"ts": 1.0, "cards": [made.card]}, {"ts": 2.0, "cards": [stopped.card]}]
    assert read_image_offers(state)[f"{IMAGE_KEY}{gen_id}"]["photo_n"] is None  # still drawing

    db.query(ImageGeneration).filter(ImageGeneration.id == gen_id).update({"status": "queued"})
    db.commit()
    assert chat_turn.run(str(gen_id)) == "succeeded"
    read = chat_turn.shown(SID, state)  # the session GET's state
    shown = read_image_offers(read)[f"{IMAGE_KEY}{gen_id}"]
    assert shown["photo_n"] == 2 and registry.registry(state) == [made.entry]  # shown, not written

    upload = ChatAttachment(id=uuid.uuid4(), public_url="u", width=1, height=1, mime_type="image/jpeg", r2_key="u")
    numbered = asyncio.run(_adopt_late_images(db, user.id, SID, state))
    written = {e["id"]: e["n"] for e in turn_photos_delta({**state, **numbered}, [upload], None)[registry.REGISTRY_KEY]}
    assert written[shown["chat_photo_id"]] == 2 and written[str(upload.id)] == 3


# ─── analytics ────────────────────────────────────────────────
@pytest.fixture()
def captured(monkeypatch):
    """Every ``analytics.capture`` call, as its kwargs (the real one no-ops in tests)."""
    calls: list[dict] = []
    monkeypatch.setattr("app.services.analytics.capture", lambda **kw: calls.append(kw))
    return calls


def _generated(calls) -> list[dict]:
    return [c["properties"] for c in calls if c["event"] == "ai_image_generated"]


def test_an_image_for_the_chat_is_placed_in_the_chat_with_no_reason(db, provider, store, captured):
    user = _user(db)
    state = _state(user)
    _ask(db, user, state, source="composer_start")
    _run(state)
    [props] = _generated(captured)
    assert (props["source"], props["placed"]) == ("composer_start", "chat") and "reason_code" not in props


def test_a_post_that_cannot_take_it_is_named_by_its_reason(db, provider, store, captured):
    user = _user(db)
    shadow = make_post(db, user, content="x", status="session_shadow")
    db.commit()
    state = _state(user, [make_session_post(id="p1", db_post_id=str(shadow.id))])
    _ask(db, user, state, target={"kind": "post", "post_id": "p1"}, source="result_edit")
    make_post_media(db, shadow, position=0, media_type="video")  # a video went on while it drew
    db.commit()
    _run(state)
    [props] = _generated(captured)
    assert (props["placed"], props["reason_code"], props["source"]) == ("chat", "media_mix", "result_edit")


def test_an_offer_press_without_a_source_is_the_offer_card(db, provider, store, captured):
    user = _user(db)
    state = _state(user)
    turn = _ask(db, user, state, offer_id="offer-1")
    assert turn["source"] == "offer_card"
    assert _ask(db, user, _state(user), offer_id="offer-2", source="offer_options")["source"] == "offer_options"
    _run(state)
    assert _generated(captured)[0]["source"] == "offer_card"


def test_a_failed_turn_sends_only_its_failure(db, provider, store, captured):
    user = _user(db)
    state = _state(user)
    _ask(db, user, state, source="result_try_again")
    provider["result"] = generate.ImageFailure("timeout")
    _run(state)
    assert _generated(captured) == []
    [failed] = [c["properties"] for c in captured if c["event"] == "ai_image_failed"]
    assert (failed["source"], failed["target"], failed["error_code"]) == ("result_try_again", "chat", "timeout")


def test_a_draw_left_by_a_stopped_node_is_sent_by_its_thread(db, provider, store, captured):
    import threading

    user = _user(db)
    state = _state(user, [make_session_post(id="p1")])
    turn = _ask(db, user, state, target={"kind": "post", "post_id": "p1"}, source="composer_chat")
    gone = threading.Event()
    gone.set()  # the node was cancelled while it drew: no finish of its own follows
    assert chat_turn.run(turn["generation_id"], turn["source"], gone) == "succeeded"
    [props] = _generated(captured)
    assert (props["placed"], props["reason_code"], props["source"]) == ("chat", "stopped", "composer_chat")


def test_a_run_whose_node_is_alive_leaves_the_event_to_finish(db, provider, store, captured):
    import threading

    user = _user(db)
    state = _state(user)
    turn = _ask(db, user, state)
    assert chat_turn.run(turn["generation_id"], None, threading.Event()) == "succeeded"
    assert _generated(captured) == []
    # A stop after it was made: the rescue's finish sends it, with where it went.
    chat_turn.rescue(str(user.id), state, turn)
    [props] = _generated(captured)
    assert props["placed"] == "chat" and props["source"] is None


def test_the_drawing_chip_names_one_fixed_shape():
    """The placeholder took a square for a 16:9 ask — the chip names the shape."""
    from app.agents.graph.pipeline.image_draw import drawing_chip

    assert drawing_chip(["16:9"]) == "draw_image_16x9"
    assert drawing_chip(["4:5", "4:5"]) == "draw_image_4x5"
    assert drawing_chip(["1:1"]) == drawing_chip(["16:9", "1:1"]) == drawing_chip(["match"]) == drawing_chip([None]) == "draw_image"
