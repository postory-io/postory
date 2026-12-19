"""The chat composer's Generate image as a turn: ``POST
/api/sessions/{id}/messages`` with ``intent="generate_image"`` — the image's own gates
before anything is written to the chat (and the slot released), no chat-credit check,
one generation per press, the turn's photos numbered, and the ``image`` card read back
on the GET. No model runs: the dispatch is captured."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from app.agents.shared.constants import ACTION_CARDS_LOG_KEY, TURN_IMAGE_KEY, TURN_INTENT_KEY, TURN_RECORD_KEY
from app.models.chat_attachment import ChatAttachment
from app.models.image_generation import ImageGeneration
from app.services.chat_attachments import registry
from app.services.images.models import IMAGE_MODELS
from app.services.sessions.messages import invalidate_messages_cache
from app.services.task_redis import get_session_task
from tests.factories.adk_sessions import fake_adk, make_session_post, make_session_state  # noqa: F401
from tests.factories.credits import make_credit_purchase
from tests.support.fakes.redis import fake_redis  # noqa: F401

pytestmark = pytest.mark.integration

NANO = IMAGE_MODELS["google/gemini-nano-banana-3"].id


@pytest.fixture(autouse=True)
def _graph_dispatch(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "studio_stub_turn", False)


@pytest.fixture()
def dispatched(monkeypatch):
    from tests.support.turns import record_turns

    return record_turns(monkeypatch)


def photo(db, user, *, session_id=None) -> str:
    photo_id = uuid4()
    db.add(ChatAttachment(
        id=photo_id, user_id=user.id, r2_key=f"{user.id}/chat/{photo_id}.jpg",
        incoming_key=f"chat-incoming/{user.id}/{photo_id}", public_url=f"http://media/{user.id}/chat/{photo_id}.jpg",
        mime_type="image/jpeg", file_size=10, width=40, height=30, status="uploaded", session_id=session_id,
    ))
    db.commit()
    return str(photo_id)


def image(**over) -> dict:
    body = {"prompt": "a lighthouse at dusk", "model": NANO, "aspect": "1:1", "references": [],
            "target": {"kind": "chat"}, "idempotency_key": str(uuid4())}
    body.update(over)
    return body


def send(client, sid, headers, *, message="a lighthouse at dusk", **body):
    return client.post(f"/api/sessions/{sid}/messages",
                       json={"message": message, "intent": "generate_image", **body}, headers=headers)


def code_of(response) -> str:
    """The refusal's code: top level (coded errors), else in ``detail`` (the service's 422s, the credit wall)."""
    body = response.json()
    return body.get("code") or (body.get("detail") or {}).get("code")


def generations(db, user) -> list[ImageGeneration]:
    db.expire_all()
    return db.query(ImageGeneration).filter(ImageGeneration.user_id == user.id).all()


def test_an_image_turn_asks_for_its_generation_and_numbers_its_photos(
    client, db, fake_adk, user, as_user, fake_redis, dispatched,
):
    make_credit_purchase(db, user)
    sid = fake_adk.seed(user.id, state=make_session_state())
    new = photo(db, user)
    body = image(references=[{"kind": "chat_photo", "id": new}], aspect="match")

    sent = send(client, sid, as_user, message="", image=body, attachment_ids=[new], client_turn_id="ct-1")

    assert sent.status_code == 200, sent.text
    [row] = generations(db, user)
    assert (row.status, row.session_id, row.post_id, row.prompt) == ("queued", sid, None, "a lighthouse at dusk")
    assert row.price_credits == IMAGE_MODELS[NANO].price_credits_for(1) and row.aspect != "match"
    state = fake_adk.raw_state(user.id, sid)
    assert state[TURN_INTENT_KEY] == "generate_image"
    assert state[TURN_IMAGE_KEY] == {"generation_id": str(row.id), "target": {"kind": "chat", "post_id": None},
                                     "replace_media_id": None, "before_media_id": None, "offer_id": None,
                                     "aspect": "match", "source": None, "version_of": None}
    assert state[TURN_RECORD_KEY]["message"] == "a lighthouse at dusk"  # the bubble is the prompt
    assert [(e["n"], e["id"]) for e in state[registry.REGISTRY_KEY]] == [(1, new)]
    assert state[registry.PENDING_TURN_META_KEY] == {"photos": [new], "client_turn_id": "ct-1"}
    assert len(dispatched) == 1

    # The same press again (a resend): the same row, no second turn.
    clear_slot(user, sid)
    again = send(client, sid, as_user, image=body, attachment_ids=[new])
    assert again.status_code == 200 and len(generations(db, user)) == 1 and len(dispatched) == 1
    assert get_session_task(sid) is None


def test_an_image_turn_draws_at_the_tier_it_names(client, db, fake_adk, user, as_user, fake_redis, dispatched):
    make_credit_purchase(db, user)
    sid = fake_adk.seed(user.id, state=make_session_state())
    assert send(client, sid, as_user, image=image(resolution="4K")).status_code == 200
    [row] = generations(db, user)
    assert (row.resolution, row.price_credits) == ("4K", IMAGE_MODELS[NANO].price_credits_for(0, "4K"))


def test_a_post_target_must_be_on_the_board_and_replace_needs_a_post(
    client, db, fake_adk, user, as_user, fake_redis, dispatched,
):
    make_credit_purchase(db, user)
    sid = fake_adk.seed(user.id, state=make_session_state(posts=[make_session_post(id="p1")]))

    gone = send(client, sid, as_user, image=image(target={"kind": "post", "post_id": "p9"}))
    assert gone.status_code == 422 and code_of(gone) == "image_target_unavailable"
    assert send(client, sid, as_user, image=image(replace_media_id=str(uuid4()))).status_code == 422
    assert generations(db, user) == [] and dispatched == []

    ok = send(client, sid, as_user, image=image(target={"kind": "post", "post_id": "p1"}, replace_media_id=str(uuid4())))
    assert ok.status_code == 200, ok.text
    assert fake_adk.raw_state(user.id, sid)[TURN_IMAGE_KEY]["target"] == {"kind": "post", "post_id": "p1"}


def test_an_image_turn_skips_the_chat_credit_check(client, db, fake_adk, user, as_user, fake_redis, dispatched,
                                                    monkeypatch):
    from app.services.plan_limits import LimitExceeded
    from app.services.sessions import chat

    def no_chat_credits(*a, **kw):
        raise LimitExceeded(code="credit_limit", metric="credits", current=1, limit=0, plan="free", upgrade_message="out")

    monkeypatch.setattr(chat, "check_chat_credits", no_chat_credits)
    make_credit_purchase(db, user)
    sid = fake_adk.seed(user.id, state=make_session_state())
    assert send(client, sid, as_user, image=image()).status_code == 200
    clear_slot(user, sid)
    assert client.post(f"/api/sessions/{sid}/messages", json={"message": "hi"}, headers=as_user).status_code == 429


def test_the_shape_of_an_image_turn(client, db, fake_adk, user, as_user, fake_redis):
    sid = fake_adk.seed(user.id, state=make_session_state())
    no_image = client.post(f"/api/sessions/{sid}/messages", json={"message": "x", "intent": "generate_image"},
                           headers=as_user)
    stray = client.post(f"/api/sessions/{sid}/messages", json={"message": "x", "image": image()}, headers=as_user)
    no_post_id = send(client, sid, as_user, image=image(target={"kind": "post"}))
    assert (no_image.status_code, stray.status_code, no_post_id.status_code) == (422, 422, 422)


def clear_slot(user, sid):
    from app.services.task_redis import clear_task_keys

    clear_task_keys(str(user.id), sid, get_session_task(sid))


def test_the_get_reads_an_image_card_as_its_generation_stands(client, db, fake_adk, user, as_user, fake_redis):
    from google.adk.events import Event
    from google.genai import types

    make_credit_purchase(db, user)
    sid = fake_adk.seed(user.id, state=make_session_state(_user_id=str(user.id)))
    made = photo(db, user, session_id=sid)
    row = ImageGeneration(
        id=uuid4(), user_id=user.id, prompt="a lighthouse", model=NANO, aspect="1:1", status="running",
        price_credits=14, credits_charged=0, idempotency_key=uuid4(), session_id=sid, references=[],
    )
    db.add(row)
    db.commit()
    stamp = time.time()
    card = {"kind": "image", "generation": {"id": str(row.id), "status": "running", "error_code": None,
                                            "credits_charged": 0, "image_url": None},
            "chat_photo_id": None, "photo_n": None, "prompt": "a lighthouse", "model": NANO, "aspect": "1:1",
            "references": [], "price_credits": 14, "placed": None, "reason_code": "stopped",
            "closing": {"reason": "cancelled", "failure": None, "language": "en"}}
    raw = fake_adk.raw(user.id, sid)
    raw.state[ACTION_CARDS_LOG_KEY] = [{"ts": stamp, "cards": [card]}]
    drawing = ("Stopped. The image already drawing will finish and is charged when it lands — it will show up "
               "in this chat and your media library.")
    raw.events.append(Event(invocation_id="inv-1", author="posts_wf", timestamp=stamp + 1,
                            content=types.Content(role="model", parts=[types.Part(text=drawing)])))

    def read_message():
        invalidate_messages_cache(sid)
        messages = client.get(f"/api/sessions/{sid}", headers=as_user).json()["messages"]
        [shown] = [m for m in messages if any(c["kind"] == "image" for c in (m.get("cards") or []))]
        return shown

    def read_card():
        [shown] = [c for c in read_message()["cards"] if c["kind"] == "image"]
        return shown

    assert read_card()["generation"]["status"] == "running"
    assert read_message()["content"] == drawing

    # Made after the Stop, then numbered by the next turn.
    row.status, row.chat_attachment_id, row.credits_charged = "succeeded", UUID(made), 12
    row.finished_at = datetime.now(timezone.utc)
    db.commit()
    raw.state[registry.REGISTRY_KEY] = [{"n": 5, "id": made, "url": "u", "generated": True}]
    shown = read_card()
    assert shown["generation"]["status"] == "succeeded" and shown["generation"]["credits_charged"] == 12
    assert shown["generation"]["image_url"] == f"http://media/{user.id}/chat/{made}.jpg"
    assert (shown["chat_photo_id"], shown["photo_n"]) == (made, 5)
    # The stopped turn's line says what came of it, never "still being drawn" now.
    assert read_message()["content"] == ("Stopped. Here's your image — photo 5. The turn stopped before it went on a post "
                                         "— it's in this chat and your media library.")

    # Deleted from the chat: no picture to show, the rest stands.
    raw.state[registry.REMOVED_KEY] = [made]
    assert read_card()["generation"]["image_url"] is None


def test_the_get_closes_a_draw_a_worker_restart_lost(client, db, fake_adk, user, as_user, fake_redis):
    """A draw lost to a worker restart stays ``running``: the GET closes it past
    ``jobs.STALE_AFTER`` as the dialog's poll does (``timeout``, nothing charged), so the
    card shows the failure with Try again; the stopped turn's line (uk) says so too."""
    from datetime import timedelta

    from google.adk.events import Event
    from google.genai import types

    from app.services.images import jobs

    sid = fake_adk.seed(user.id, state=make_session_state(_user_id=str(user.id)))
    started = datetime.now(timezone.utc) - jobs.STALE_AFTER - timedelta(seconds=5)
    lost, live = (ImageGeneration(
        id=uuid4(), user_id=user.id, prompt="a lighthouse", model=NANO, aspect="1:1", status="running",
        price_credits=14, credits_charged=0, idempotency_key=uuid4(), session_id=sid, references=[],
        started_at=at,
    ) for at in (started, datetime.now(timezone.utc)))
    db.add_all([lost, live])
    db.commit()
    stamp = time.time()

    def card(row, closing=None) -> dict:
        return {"kind": "image", "generation": {"id": str(row.id), "status": "running", "error_code": None,
                                                "credits_charged": 0, "image_url": None},
                "prompt": "a lighthouse", "model": NANO, "aspect": "1:1", "references": [], "price_credits": 14,
                "placed": None, "reason_code": "stopped", **({"closing": closing} if closing else {})}

    raw = fake_adk.raw(user.id, sid)
    raw.state[ACTION_CARDS_LOG_KEY] = [
        {"ts": stamp, "cards": [card(lost, {"reason": "cancelled", "failure": None, "language": "uk"})]},
        {"ts": stamp + 2, "cards": [card(live)]},
    ]
    for at, text in ((stamp + 1, "Генерацію зупинено. Картинка ще малюється."), (stamp + 3, "Drawing.")):
        raw.events.append(Event(invocation_id=f"inv-{at}", author="posts_wf", timestamp=at,
                                content=types.Content(role="model", parts=[types.Part(text=text)])))
    invalidate_messages_cache(sid)

    messages = client.get(f"/api/sessions/{sid}", headers=as_user).json()["messages"]

    shown = {c["generation"]["id"]: (m["content"], c) for m in messages for c in (m.get("cards") or [])}
    content, closed = shown[str(lost.id)]
    assert (closed["generation"]["status"], closed["generation"]["error_code"]) == ("failed", "timeout")
    assert closed["generation"]["credits_charged"] == 0
    # The image's line is English whatever the chat's language.
    assert content.endswith(" The image couldn't be made: it took too long.")
    assert shown[str(live.id)][1]["generation"]["status"] == "running"
    db.expire_all()
    assert (db.get(ImageGeneration, lost.id).status, db.get(ImageGeneration, live.id).status) == ("failed", "running")


def test_the_get_reads_where_each_image_is_now(client, db, fake_adk, user, as_user, fake_redis):
    """An image card's ``placed`` is where its image is now, by its copies on the board's
    posts: one a newer image replaced reads ``replaced_on`` that post (a later image turn's
    replace, or a post card's Edit with AI); one put on a post after its turn (the agent,
    Add to post) reads that post, its turn's ``reason_code`` kept."""
    from google.adk.events import Event
    from google.genai import types

    from app.models.post_media import PostMedia
    from app.services.chat_attachments.attach import photo_key
    from tests.factories import make_post

    first, second = make_post(db, user, content="one", status="session_shadow"), make_post(db, user, content="two")
    db.commit()
    posts = [make_session_post(id="p1", db_post_id=str(first.id)),
             make_session_post(id="p2", saved_draft_id=str(second.id), parts=["two", "three"], is_thread=True)]
    sid = fake_adk.seed(user.id, state=make_session_state(_user_id=str(user.id), posts=posts))
    now = datetime.now(timezone.utc)

    def made(**over) -> tuple[ImageGeneration, str]:
        chat_photo = photo(db, user, session_id=sid)
        row = ImageGeneration(
            id=uuid4(), user_id=user.id, prompt="a lighthouse", model=NANO, aspect="1:1", status="succeeded",
            price_credits=14, credits_charged=12, idempotency_key=uuid4(), session_id=sid, references=[],
            chat_attachment_id=UUID(chat_photo), finished_at=now, **over,
        )
        db.add(row)
        db.commit()
        return row, chat_photo

    def copy(post, chat_photo, n) -> str:
        media = PostMedia(
            id=uuid4(), post_id=post.id, user_id=user.id, r2_key=f"k/{uuid4()}.jpg", public_url="http://m",
            media_type="image", mime_type="image/jpeg", file_size=10, status="uploaded",
            file_name=f"chat-photo-{n}-{photo_key(UUID(chat_photo))}.jpg",
        )
        db.add(media)
        db.commit()
        return str(media.id)

    def card(row, chat_photo, n, placed=None, reason=None) -> dict:
        return {"kind": "image", "generation": {"id": str(row.id), "status": "succeeded", "error_code": None,
                                                "credits_charged": 12, "image_url": None},
                "chat_photo_id": chat_photo, "photo_n": n, "prompt": "a lighthouse", "model": NANO,
                "aspect": "1:1", "references": [], "price_credits": 14, "placed": placed, "reason_code": reason}

    # 1: on post 2, then replaced there by 2 (an Edit of it in the chat).
    old, old_photo = made()
    old_media = str(uuid4())  # its copy is gone: the newer image took its place
    new, new_photo = made()
    new_media = copy(second, new_photo, 2)
    # 3: drawn for the chat, then put on post 1 by the agent.
    later, later_photo = made()
    copy(first, later_photo, 3)
    # 4: on post 1, then replaced by a post card's Edit with AI (a direct generation).
    edited, edited_photo = made()
    edited_media = str(uuid4())
    db.add(ImageGeneration(
        id=uuid4(), user_id=user.id, post_id=first.id, prompt="brighter", model=NANO, aspect="1:1",
        status="succeeded", price_credits=14, credits_charged=12, idempotency_key=uuid4(), references=[],
        replace_media_id=UUID(edited_media), finished_at=now,
    ))
    # 5: on post 1, then taken off it by hand.
    removed, removed_photo = made()
    db.commit()
    raw = fake_adk.raw(user.id, sid)
    raw.state[registry.REGISTRY_KEY] = [
        {"n": n, "id": p, "url": "u", "generated": True}
        for n, p in enumerate((old_photo, new_photo, later_photo, edited_photo, removed_photo), start=1)
    ]
    stamp = time.time()
    raw.events.append(Event(invocation_id="inv-1", author="posts_wf", timestamp=stamp + 1,
                            content=types.Content(role="model", parts=[types.Part(text="Here they are.")])))
    raw.state[ACTION_CARDS_LOG_KEY] = [{"ts": stamp, "cards": [
        card(old, old_photo, 1, {"session_post_id": "p2", "number": 2, "media_id": old_media}),
        card(new, new_photo, 2, {"session_post_id": "p2", "number": 2, "media_id": new_media,
                                 "replaced_media_id": old_media}),
        card(later, later_photo, 3, reason="no_target"),
        card(edited, edited_photo, 4, {"session_post_id": "p1", "number": 1, "media_id": edited_media}),
        card(removed, removed_photo, 5, {"session_post_id": "p1", "number": 1, "media_id": str(uuid4())}),
    ]}]
    invalidate_messages_cache(sid)
    messages = client.get(f"/api/sessions/{sid}", headers=as_user).json()["messages"]
    shown = {c["photo_n"]: c for m in messages for c in (m.get("cards") or []) if c["kind"] == "image"}

    assert shown[1]["placed"] is None
    assert (shown[1]["replaced_on"]["session_post_id"], shown[1]["replaced_on"]["number"]) == ("p2", 2)
    # Post 2 is a thread: the copy is on its first part.
    assert shown[2]["placed"] == {"session_post_id": "p2", "number": 2, "media_id": new_media,
                                  "replaced_media_id": old_media, "part": 1}
    assert shown[2]["replaced_on"] is None
    assert (shown[3]["placed"]["session_post_id"], shown[3]["placed"]["number"], shown[3]["placed"]["part"]) == ("p1", 1, None)
    assert shown[3]["reason_code"] == "no_target"
    assert shown[4]["placed"] is None and shown[4]["replaced_on"]["number"] == 1
    assert shown[5]["placed"] is None and shown[5]["replaced_on"] is None


def test_an_image_put_on_a_post_later_then_replaced_there_reads_replaced_on_it(
    client, db, fake_adk, user, as_user, fake_redis,
):
    """The owner's sequence: photo 1 drawn on the start page with no posts (its turn's
    ``no_target``), "Write a post for this image" copied it onto post 1, then an offer redrew
    that copy in place (``replace_media_id`` = the copy, gone since). Photo 1's card reads
    "replaced on post 1", never "no post was chosen"; a draw stopped whose post left the
    board since reads ``post_gone``, its line saying so."""
    from google.adk.events import Event
    from google.genai import types

    from app.models.post_media import PostMedia
    from app.services.chat_attachments.attach import photo_key
    from tests.factories import make_post

    shadow = make_post(db, user, content="one", status="session_shadow")
    db.commit()
    sid = fake_adk.seed(user.id, state=make_session_state(
        _user_id=str(user.id), posts=[make_session_post(id="p1", db_post_id=str(shadow.id))]))
    now = datetime.now(timezone.utc)

    def made(status="succeeded") -> tuple[ImageGeneration, str]:
        chat_photo = photo(db, user, session_id=sid)
        row = ImageGeneration(
            id=uuid4(), user_id=user.id, prompt="a coffee shop", model=NANO, aspect="1:1", status=status,
            price_credits=14, credits_charged=12, idempotency_key=uuid4(), session_id=sid, references=[],
            chat_attachment_id=UUID(chat_photo), finished_at=now,
        )
        db.add(row)
        db.commit()
        return row, chat_photo

    def card(row, chat_photo, n, placed=None, reason=None, **extra) -> dict:
        return {"kind": "image", "generation": {"id": str(row.id), "status": row.status, "error_code": None,
                                                "credits_charged": 12, "image_url": None},
                "chat_photo_id": chat_photo, "photo_n": n, "prompt": "a coffee shop", "model": NANO,
                "aspect": "1:1", "references": [], "price_credits": 14, "placed": placed, "reason_code": reason,
                **extra}

    first, first_photo = made()
    gone_copy = str(uuid4())  # the copy "Write a post" put on post 1: an offer's turn redrew it in place
    evening, evening_photo = made()
    media = PostMedia(
        id=uuid4(), post_id=shadow.id, user_id=user.id, r2_key=f"k/{uuid4()}.jpg", public_url="http://m",
        media_type="image", mime_type="image/jpeg", file_size=10, status="uploaded",
        file_name=f"chat-photo-2-{photo_key(UUID(evening_photo))}.jpg",
    )
    db.add(media)
    stopped, stopped_photo = made()
    db.commit()
    raw = fake_adk.raw(user.id, sid)
    raw.state[registry.REGISTRY_KEY] = [
        {"n": n, "id": p, "url": "u", "generated": True}
        for n, p in enumerate((first_photo, evening_photo, stopped_photo), start=1)
    ]
    stamp = time.time()
    raw.state[ACTION_CARDS_LOG_KEY] = [
        {"ts": stamp, "cards": [card(first, first_photo, 1, reason="no_target")]},
        {"ts": stamp + 2, "cards": [card(evening, evening_photo, 2, {
            "session_post_id": "p1", "number": 1, "media_id": str(media.id), "replaced_media_id": gone_copy,
            "replaced_photo_key": photo_key(UUID(first_photo)),
        })]},
        # Stopped while it drew for post 2, archived since (off the board).
        {"ts": stamp + 4, "cards": [card(stopped, stopped_photo, 3, reason="stopped", closing={
            "reason": "cancelled", "failure": None, "language": "en", "target_post_id": "p2"})]},
    ]
    for at, text in ((stamp + 1, "Here's your image."), (stamp + 3, "Replaced."),
                     (stamp + 5, "Stopped. The image is still being drawn.")):
        raw.events.append(Event(invocation_id=f"inv-{at}", author="posts_wf", timestamp=at,
                                content=types.Content(role="model", parts=[types.Part(text=text)])))
    invalidate_messages_cache(sid)

    messages = client.get(f"/api/sessions/{sid}", headers=as_user).json()["messages"]
    shown = {c["photo_n"]: (m["content"], c) for m in messages for c in (m.get("cards") or []) if c["kind"] == "image"}

    older = shown[1][1]
    assert older["placed"] is None
    assert (older["replaced_on"]["session_post_id"], older["replaced_on"]["number"]) == ("p1", 1)
    assert older["replaced_on"]["media_id"] == gone_copy
    assert shown[2][1]["placed"]["media_id"] == str(media.id) and shown[2][1]["replaced_on"] is None
    content, card3 = shown[3]
    assert card3["reason_code"] == "post_gone" and card3["placed"] is None
    assert content == ("Stopped. Here's your image — photo 3. That post is no longer here, "
                       "so the image stays in this chat.")


def test_an_image_on_a_post_replaced_by_edit_with_ai_reads_replaced_on_it(
    client, db, fake_adk, user, as_user, fake_redis,
):
    """Photo 1 drawn with no post (``no_target``), put on post 1 later (a copy by its
    file name), then that copy redrawn by the post card's Edit with AI — a generation onto
    the post with ``replace_media_id`` = the copy and ``replaced_photo_key`` = photo 1's.
    Photo 1's card reads "replaced on post 1"; a photo only ever drawn for the chat keeps
    its reason."""
    from google.adk.events import Event
    from google.genai import types

    from app.services.chat_attachments.attach import photo_key
    from tests.factories import make_post

    shadow = make_post(db, user, content="one", status="session_shadow")
    db.commit()
    sid = fake_adk.seed(user.id, state=make_session_state(
        _user_id=str(user.id), posts=[make_session_post(id="p1", db_post_id=str(shadow.id))]))
    now = datetime.now(timezone.utc)
    rows = []
    for _ in range(2):
        chat_photo = photo(db, user, session_id=sid)
        rows.append((ImageGeneration(
            id=uuid4(), user_id=user.id, prompt="a coffee shop", model=NANO, aspect="1:1", status="succeeded",
            price_credits=14, credits_charged=12, idempotency_key=uuid4(), session_id=sid, references=[],
            chat_attachment_id=UUID(chat_photo), finished_at=now,
        ), chat_photo))
    gone_copy = uuid4()
    db.add_all([row for row, _ in rows])
    db.add(ImageGeneration(
        id=uuid4(), user_id=user.id, post_id=shadow.id, prompt="darker", model=NANO, aspect="1:1",
        status="succeeded", price_credits=14, credits_charged=12, idempotency_key=uuid4(), references=[],
        replace_media_id=gone_copy, replaced_photo_key=photo_key(UUID(rows[0][1])), finished_at=now,
    ))
    db.commit()
    raw = fake_adk.raw(user.id, sid)
    raw.state[registry.REGISTRY_KEY] = [{"n": n, "id": p, "url": "u", "generated": True}
                                        for n, (_row, p) in enumerate(rows, start=1)]
    stamp = time.time()
    raw.state[ACTION_CARDS_LOG_KEY] = [{"ts": stamp, "cards": [
        {"kind": "image", "generation": {"id": str(row.id), "status": "succeeded", "error_code": None,
                                         "credits_charged": 12, "image_url": None},
         "chat_photo_id": p, "photo_n": n, "prompt": "a coffee shop", "model": NANO, "aspect": "1:1",
         "references": [], "price_credits": 14, "placed": None, "reason_code": "no_target"}
        for n, (row, p) in enumerate(rows, start=1)
    ]}]
    raw.events.append(Event(invocation_id="inv-1", author="posts_wf", timestamp=stamp + 1,
                            content=types.Content(role="model", parts=[types.Part(text="Here they are.")])))
    invalidate_messages_cache(sid)

    messages = client.get(f"/api/sessions/{sid}", headers=as_user).json()["messages"]
    shown = {c["photo_n"]: c for m in messages for c in (m.get("cards") or []) if c["kind"] == "image"}

    assert shown[1]["placed"] is None
    assert (shown[1]["replaced_on"]["session_post_id"], shown[1]["replaced_on"]["number"],
            shown[1]["replaced_on"]["media_id"]) == ("p1", 1, str(gone_copy))
    assert shown[2]["replaced_on"] is None and shown[2]["reason_code"] == "no_target"


# ─── no image mode ──────────────────────────────
GROK = IMAGE_MODELS["x-ai/grok-imagine-image-2.0"]


def test_an_image_turn_needs_its_prompt_and_target_again(client, db, fake_adk, user, as_user, fake_redis, dispatched):
    """Image mode's Send is gone: the image turn is the card press it was."""
    make_credit_purchase(db, user)
    sid = fake_adk.seed(user.id, state=make_session_state())
    for body in ({"compose": True, "model": GROK.id, "aspect": "1:1", "idempotency_key": str(uuid4())},
                 {"model": GROK.id, "aspect": "1:1", "prompt": "a cat", "idempotency_key": str(uuid4())}):
        refused = send(client, sid, as_user, message="a cat", image=body)
        assert refused.status_code == 422, refused.text
    assert dispatched == [] and generations(db, user) == []


def test_a_message_carries_the_image_settings_for_what_it_draws(client, db, fake_adk, user, as_user, fake_redis,
                                                                dispatched):
    from app.agents.shared.constants import TURN_DRAW_QUEUE_KEY, TURN_DRAWS_KEY, TURN_IMAGE_DEFAULTS_KEY

    make_credit_purchase(db, user)
    sid = fake_adk.seed(user.id, state=make_session_state(posts=[make_session_post(id="p1")]))
    sent = client.post(f"/api/sessions/{sid}/messages", headers=as_user,
                       json={"message": "write a post and make an image for it",
                             "image_defaults": {"model": GROK.id, "aspect": "16:9", "aspect_picked": True,
                                                "resolution": "2K", "target": {"kind": "post", "post_id": "p1"}}})
    assert sent.status_code == 200, sent.text
    state = fake_adk.raw_state(user.id, sid)
    assert state[TURN_IMAGE_DEFAULTS_KEY] == {"model": GROK.id, "aspect": "16:9", "aspect_picked": True,
                                              "resolution": "2K", "target": {"kind": "post", "post_id": "p1"},
                                              "edit_photo_id": None, "replace_media_id": None, "version_of": None}
    assert state[TURN_DRAW_QUEUE_KEY] is None and state[TURN_DRAWS_KEY] is None
    assert generations(db, user) == []  # the turn draws what it is asked for, not dispatch
    clear_slot(user, sid)
    target_absent = client.post(f"/api/sessions/{sid}/messages", headers=as_user,
                                json={"message": "and another", "image_defaults": {"model": GROK.id, "aspect": "1:1"}})
    assert target_absent.status_code == 200
    assert fake_adk.raw_state(user.id, sid)[TURN_IMAGE_DEFAULTS_KEY] == {
        "model": GROK.id, "aspect": "1:1", "aspect_picked": None, "resolution": None, "target": None,
        "edit_photo_id": None, "replace_media_id": None, "version_of": None}
    clear_slot(user, sid)
    assert client.post(f"/api/sessions/{sid}/messages", headers=as_user, json={"message": "and more"}).status_code == 200
    assert fake_adk.raw_state(user.id, sid)[TURN_IMAGE_DEFAULTS_KEY] is None
