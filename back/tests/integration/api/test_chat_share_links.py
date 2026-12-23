"""Public chats: the owner's controls and the token-only read behind ``/share/<token>``.

Anyone with the URL reads the answer, so the tests pin who can open a chat (its owner alone),
that private again kills the token for good, and that nothing outside the allow-list
(``schemas/shared_chat.py``) is in the body: a marker sits in every private field.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from app.models.chat_share_link import ChatShareLink
from app.schemas.session import ActionCard, ChatMessage, MessageType, SessionDetailResponse
from app.services import chat_share_links as service
from app.services import shared_chat_view
from tests.factories import auth_headers, make_connection, make_post, make_post_media, make_user, make_x_connection
from tests.factories.adk_db_sessions import (
    adk_db_service, delete_adk_sessions, install_adk_db_service, make_db_adk_session,
)

pytestmark = [pytest.mark.db, pytest.mark.integration]

PUBLIC = "/api/public/chat"
NOW = datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)


@pytest.fixture()
def seed(monkeypatch):
    local = getattr(asyncio.get_event_loop_policy(), "_local", None)
    parked = getattr(local, "_loop", None)
    adk = adk_db_service()
    install_adk_db_service(monkeypatch, adk)
    created: list[str] = []

    def make(user, state=None, messages=(("user", "Write a tea post"), ("root_agent", "Here it is."))):
        sid = make_db_adk_session(
            adk, str(user.id), session_id=str(uuid.uuid4()),
            state={"_user_id": str(user.id), "session_name": "Tea launch", **(state or {})}, messages=messages,
        )
        created.append(sid)
        return sid

    try:
        yield make
    finally:
        delete_adk_sessions(created)
        asyncio.set_event_loop(parked)


def _link(sid: str) -> str:
    return f"/api/sessions/{sid}/share-link"


def _token(url: str) -> str:
    return url.rsplit("/share/", 1)[1]


def _board_post(**fields) -> dict:
    return {"id": str(uuid.uuid4()), "post": "Tea is calm.", "created_at": NOW.isoformat(),
            "updated_at": NOW.isoformat(), **fields}


# --- who can open it ------------------------------------------------------- #
def test_the_owner_makes_one_link_and_a_guest_reads_the_chat(client, db, seed):
    user = make_user(db)
    sid = seed(user)
    headers = auth_headers(user)
    assert client.get(_link(sid), headers=headers).json() == {"link": None}

    first = client.post(_link(sid), headers=headers)
    second = client.post(_link(sid), headers=headers)

    assert first.status_code == 200, first.text
    assert second.json()["url"] == first.json()["url"]
    assert client.get(_link(sid), headers=headers).json()["link"]["url"] == first.json()["url"]
    assert db.query(ChatShareLink).filter(ChatShareLink.session_id == sid).count() == 1
    r = client.get(f"{PUBLIC}/{_token(first.json()['url'])}")
    assert r.status_code == 200, r.text
    assert r.headers["x-robots-tag"].startswith("noindex")
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["title"] == "Tea launch"
    assert [(m["role"], m["content"]) for m in body["messages"]] == [
        ("user", "Write a tea post"), ("agent", "Here it is."),
    ]
    for private in (sid, user.id, user.email):
        assert str(private) not in r.text


@pytest.mark.parametrize("admin", [False, True])
def test_only_the_owner_can_make_read_or_revoke_the_link(client, db, seed, admin):
    owner, other = make_user(db), make_user(db, is_admin=admin)
    sid = seed(owner)
    url = client.post(_link(sid), headers=auth_headers(owner)).json()["url"]

    for method in (client.get, client.post, client.delete):
        assert method(_link(sid), headers=auth_headers(other)).status_code == 404
    assert client.post(_link(sid)).status_code in (401, 403)
    assert db.query(ChatShareLink).count() == 1
    assert client.get(f"{PUBLIC}/{_token(url)}").status_code == 200


def test_an_empty_chat_and_a_legacy_assistant_chat_are_never_public(client, db, seed):
    user = make_user(db)
    empty = client.post(_link(seed(user, messages=())), headers=auth_headers(user))
    legacy = client.post(_link(seed(user, {"surface": "assistant"})), headers=auth_headers(user))
    assert (empty.status_code, legacy.status_code) == (409, 404)
    assert db.query(ChatShareLink).count() == 0


# --- private again ---------------------------------------------------------- #
def test_private_kills_the_token_and_public_again_is_a_new_one(client, db, seed):
    user = make_user(db)
    sid = seed(user)
    headers = auth_headers(user)
    old = _token(client.post(_link(sid), headers=headers).json()["url"])

    assert client.delete(_link(sid), headers=headers).status_code == 204
    assert client.delete(_link(sid), headers=headers).status_code == 204

    gone = client.get(f"{PUBLIC}/{old}")
    assert gone.status_code == 404 and gone.headers["x-robots-tag"].startswith("noindex")
    new = _token(client.post(_link(sid), headers=headers).json()["url"])
    assert new != old
    assert client.get(f"{PUBLIC}/{old}").status_code == 404
    assert client.get(f"{PUBLIC}/{new}").status_code == 200


def test_unknown_token_and_blocked_owner_are_one_404(client, db, seed):
    user = make_user(db)
    token = service.create_link(db, user.id, seed(user)).token
    unknown = client.get(f"{PUBLIC}/{service.new_token()}")
    user.status = "banned"
    db.flush()
    blocked = client.get(f"{PUBLIC}/{token}")
    assert (unknown.status_code, blocked.status_code) == (404, 404)
    assert unknown.json() == blocked.json()


def test_a_race_for_the_link_answers_the_one_already_made(db, monkeypatch):
    user = make_user(db)
    made = service.create_link(db, user.id, "race")
    token, real, calls = made.token, service.live_link, []

    def late(*args):
        calls.append(1)
        return None if len(calls) == 1 else real(*args)

    db.commit()
    monkeypatch.setattr(service, "live_link", late)
    assert service.create_link(db, user.id, "race").token == token


def test_the_chat_list_marks_a_public_chat(client, db, seed):
    user = make_user(db)
    public, private = seed(user), seed(user)
    client.post(_link(public), headers=auth_headers(user))
    rows = client.get("/api/studio/projects", headers=auth_headers(user)).json()["projects"]
    assert {r["id"]: r["is_public"] for r in rows} == {public: True, private: False}


# --- what a guest reads ------------------------------------------------------ #
def test_posts_show_each_account_version_with_media_and_no_archived_one(client, db, seed):
    user = make_user(db)
    x = make_x_connection(db, user, platform_username="acme_x", platform_display_name="Acme")
    other = make_x_connection(db, user, platform_username="acme_two")
    row = make_post(db, user, content="Tea is calm.", status="session_shadow")
    media = make_post_media(db, row, file_name="secret-plan.png")
    sid = seed(user, {
        "posts": [_board_post(
            db_post_id=str(row.id), social_connection_id=str(x.id), parts=["Tea is calm.", "Part two"], is_thread=True,
            per_connection_settings={str(other.id): {"target": True, "content_override": "Own text"}},
        )],
        "archived_posts": [_board_post(post="ARCHIVED text", archived_at=NOW.isoformat())],
    })
    token = service.create_link(db, user.id, sid).token

    r = client.get(f"{PUBLIC}/{token}")

    (post,) = r.json()["posts"]
    assert post["number"] == 1
    assert {a["handle"]: [p["text"] for p in a["parts"]] for a in post["accounts"]} == {
        "acme_x": ["Tea is calm.", "Part two"], "acme_two": ["Own text"],
    }
    assert post["accounts"][0]["parts"][0]["media"][0]["url"] == media.public_url
    body = r.text.replace(media.public_url, "")
    for private in ("ARCHIVED", "secret-plan", x.id, other.id, row.id, user.id, media.id):
        assert str(private) not in body


def test_a_post_shows_its_networks_own_settings_and_no_id(client, db, seed):
    user = make_user(db)
    pin = make_connection(db, user, platform="pinterest", platform_username="teashop")
    sid = seed(user, {"posts": [_board_post(
        social_connection_id=str(pin.id),
        per_connection_settings={str(pin.id): {"title": "Tea shelf", "board_id": "998877665544"}},
    )]})
    r = client.get(f"{PUBLIC}/{service.create_link(db, user.id, sid).token}")
    assert r.json()["posts"][0]["accounts"][0]["settings"]["title"] == "Tea shelf"
    assert "998877665544" not in r.text


def test_another_users_post_named_by_a_board_gives_no_media(client, db, seed):
    user, stranger = make_user(db), make_user(db)
    row = make_post(db, stranger, content="Theirs")
    media = make_post_media(db, row)
    sid = seed(user, {"posts": [_board_post(db_post_id=str(row.id))]})
    r = client.get(f"{PUBLIC}/{service.create_link(db, user.id, sid).token}")
    assert r.json()["posts"][0]["accounts"][0]["parts"] == [{"kind": "thread", "text": "Tea is calm.", "media": []}]
    assert media.public_url not in r.text


KINDS = ActionCard.model_fields["kind"].annotation.__args__


def _marked_card(kind: str, **shown) -> ActionCard:
    """A card of ``kind`` with a marker in every free-text field but the ``shown`` ones."""
    marked = {
        name: f"PRIVATE-{kind}-{name}" for name, field in ActionCard.model_fields.items()
        if name not in ("kind", *shown) and field.annotation in (str, str | None)
    }
    return ActionCard.model_validate({"kind": kind, **marked, "issues": ["PRIVATE-issue"],
                                      "task_ids": [str(uuid.uuid4())], **shown})


def _view(db, user, messages, posts=()):
    detail = SessionDetailResponse(
        id=uuid.uuid4(), created_at=NOW, messages=messages, posts=list(posts),
        parsed_content="PRIVATE-page", web_search_result="PRIVATE-search", unsent_message="PRIVATE-unsent",
    )
    return shared_chat_view._build(user.id, "chat", "Title", detail)


def test_no_private_field_of_any_card_or_message_reaches_the_answer(db):
    user = make_user(db)
    cards = [_marked_card(kind) for kind in KINDS if kind != "receipt"]
    cards += [
        _marked_card("receipt", action="scheduled", at=NOW.isoformat()),
        _marked_card("settings_change", setting={"what": "instructions", "after_text": "PRIVATE-instructions"}),
        _marked_card("connector_approval", connector={
            "connection_id": "PRIVATE-id", "connector": "PRIVATE-connector", "tool": "PRIVATE-tool",
            "args": {"q": "PRIVATE-args"}}),
        _marked_card("reply_offer", replies=[{"reply_to": "PRIVATE-c", "comment": "PRIVATE-comment", "draft": "PRIVATE-draft"}]),
        _marked_card("publish_offer", previews=[{"label": "PRIVATE-label", "parts": [{"text": "PRIVATE-text"}]}]),
        _marked_card("image", prompt="a red cup", photo_n=3, generation={
            "id": str(uuid.uuid4()), "status": "succeeded", "image_url": "https://cdn.test/a.png", "credits_charged": 77}),
        _marked_card("video", video={
            "prompt": "a slow pan", "sent_prompt": "PRIVATE-sent", "model": "PRIVATE-model", "aspect": "9:16",
            "duration_s": 5, "resolution": "720p", "price_credits": 480, "chat_attachment_id": "PRIVATE-att",
            "url": "https://cdn.test/a.mp4", "video_n": 2}),
        _marked_card("media_saved", saved_files=[{
            "asset_id": "PRIVATE-asset", "name": "voice.mp3", "media_type": "audio", "url": "https://cdn.test/v.mp3",
            "voice": {"connector": "PRIVATE-vc", "voice_id": "PRIVATE-vid"}}]),
    ]
    at = {"timestamp": NOW}
    chat = _view(db, user, [
        ChatMessage(type=MessageType.user, content="hi", client_turn_id="PRIVATE-turn",
                    documents=[{"id": "PRIVATE-doc", "n": 1, "name": "brief.pdf", "chars": 5}],
                    capture={"kind": "page", "url": "https://docs.test/x?key=PRIVATE-key", "title": "Doc"},
                    attachments=[{"id": "PRIVATE-photo", "n": 1, "url": "https://cdn.test/p.png", "name": "PRIVATE-name"}],
                    **at),
        ChatMessage(type=MessageType.thought, content="PRIVATE-thought", **at),
        ChatMessage(type=MessageType.tool_call, content="PRIVATE-call", tool_name="PRIVATE-tool", **at),
        ChatMessage(type=MessageType.error, content="PRIVATE-error", **at),
        ChatMessage(type=MessageType.agent, content="done", cards=cards,
                    account_sources=[{"account_id": "PRIVATE-acc", "kind": "performance", "username": "PRIVATE-user"}],
                    skills_used=[{"id": "PRIVATE-s", "slug": "PRIVATE-slug", "name": "PRIVATE-skill"}],
                    kb_sources=[{"source_id": "PRIVATE-src", "title": "Tea", "url": "https://tea.test"},
                                {"source_id": "x", "title": "PRIVATE-kb"}], **at),
    ])

    raw = chat.model_dump_json()

    assert "PRIVATE" not in raw
    assert "77" not in raw and "480" not in raw
    guest, agent = chat.messages
    assert (guest.page.host, guest.documents[0].name, guest.media[0].url) == (
        "docs.test", "brief.pdf", "https://cdn.test/p.png")
    assert [(m.kind, m.prompt, m.name) for m in agent.media] == [
        ("image", "a red cup", None), ("video", "a slow pan", None), ("audio", None, "voice.mp3")]
    assert [a.action for a in agent.actions] == ["published", "scheduled"]
    assert [s.url for s in agent.sources] == ["https://tea.test"]


def test_what_an_offers_button_made_is_shown_once_and_an_unmade_offer_never(db):
    drawn, offered = (
        {"id": str(uuid.uuid4()), "status": "succeeded", "image_url": f"https://cdn.test/{n}.png"} for n in "ab")
    clip = {"prompt": "a pan", "model": "m", "aspect": "9:16", "duration_s": 5, "resolution": "720p"}
    chat = _view(db, make_user(db), [ChatMessage(type=MessageType.agent, content="ok", timestamp=NOW, cards=[
        ActionCard(kind="image_offer", prompt="cup", generation=drawn),
        ActionCard(kind="image", prompt="cup", generation=drawn),
        ActionCard(kind="image_offer", prompt="tea", generation=offered),
        ActionCard(kind="image_offer", prompt="not made"),
        ActionCard(kind="video_offer", video={**clip, "url": "https://cdn.test/c.mp4", "video_n": 4}),
        ActionCard(kind="video_offer", video=clip),
    ])])
    assert [(m.kind, m.url, m.number) for m in chat.messages[0].media] == [
        ("image", "https://cdn.test/a.png", None), ("image", "https://cdn.test/b.png", None),
        ("video", "https://cdn.test/c.mp4", 4)]


def test_a_made_file_gone_since_is_named_with_no_url_and_one_not_made_is_not_shown(db):
    clip = {"prompt": "a pan", "model": "m", "aspect": "9:16", "duration_s": 5, "resolution": "720p", "video_n": 3}
    generation = {"id": str(uuid.uuid4())}
    cards = [ActionCard(kind="video", video={**clip, "poster_url": "https://cdn.test/p.jpg",
                                             "generation": {**generation, "status": status}})
             for status in ("succeeded", "failed", "running")]
    cards += [ActionCard(kind="image", photo_n=2, generation={**generation, "status": status})
              for status in ("succeeded", "failed")]
    chat = _view(db, make_user(db), [ChatMessage(type=MessageType.agent, content="ok", timestamp=NOW, cards=cards)])
    assert [(m.kind, m.url, m.poster_url, m.number) for m in chat.messages[0].media] == [
        ("video", None, None, 3), ("image", None, None, 2)]


def test_our_own_token_links_in_the_words_lose_their_token(db):
    """A client's approval link in a reply lets whoever opens it approve: never a guest of the chat."""
    token = "Aa0-_" * 6 + "zz"
    at = {"timestamp": NOW}
    base = service.share_url("x").removesuffix("/share/x")
    chat = _view(db, make_user(db), [
        ChatMessage(type=MessageType.user, content=f"is postory.io/r/{token} approved?", **at),
        ChatMessage(type=MessageType.agent, content=(
            f"[Approval]({base}/r/{token}), preview {base}/p/{token}. See https://a.test/p/my-long-post-about-green-tea"
        ), **at),
    ])
    assert token not in chat.model_dump_json()
    assert chat.messages[1].content == (
        f"[Approval]({base}/r/…), preview {base}/p/…. See https://a.test/p/my-long-post-about-green-tea")


def test_a_token_link_is_closed_in_a_post_a_prompt_and_as_a_bare_path(db):
    token = "Aa0-_" * 6 + "zz"
    generation = {"id": str(uuid.uuid4()), "status": "succeeded", "kind": "image", "created_at": NOW.isoformat(),
                  "image_url": "https://cdn.test/i.png"}
    chat = _view(db, make_user(db), [ChatMessage(
        type=MessageType.agent, timestamp=NOW, content=f"Open /r/{token} or /api/public/review/{token}, not r/tea.",
        cards=[ActionCard(kind="image", photo_n=1, prompt=f"a QR of https://postory.io/r/{token}",
                          generation=generation)],
    )], posts=[_board_post(post=f"Approve: https://postory.io/r/{token}")])
    assert token not in chat.model_dump_json()
    assert chat.messages[0].content == "Open /r/… or /api/public/review/…, not r/tea."
    assert chat.posts and chat.messages[0].media[0].url == "https://cdn.test/i.png"


@pytest.mark.parametrize("before, kept", [
    ("Approval:/r/", False), ("(/r/", False), ("https://postory.io:443/r/", False), ("www.postory.io/share/", False),
    ("https://a.test/?next=https://postory.io/r/", False), ("https://postory.io/api/public/review/", False),
    ("https://cdn.test/api/public/share/", True), ("https://a.test/r/", True), ("a.test/p/", True),
])
def test_only_our_own_token_links_are_closed(before, kept):
    token = "Aa0-_" * 6 + "zz"
    assert shared_chat_view._without_tokens(f"{before}{token}") == before + (token if kept else "…")


def test_a_connectors_media_is_shown_and_its_document_address_never(db, monkeypatch):
    from app.services.sessions import media_refs

    kinds = {"1a2b3c4d:1": ("image", "https://cdn.test/a.png"), "1a2b3c4d:2": ("link", "https://docs.test/x?sig=PRIVATE")}
    monkeypatch.setattr(media_refs, "resolve", lambda _db, _user, _sid, refs: [
        {"ref": r, "url": kinds[r][1], "kind": kinds[r][0], "host": "h.test", "name": "f"} for r in refs])
    chat = _view(db, make_user(db), [ChatMessage(
        type=MessageType.agent, timestamp=NOW, content="![a](1a2b3c4d:1) [b](1a2b3c4d:2)")])
    assert [f.url for f in chat.messages[0].files] == ["https://cdn.test/a.png"]
    assert "docs.test" not in chat.model_dump_json() and "00000000:0" in chat.messages[0].content


def test_a_files_ref_becomes_an_opaque_name_of_the_answer(db, monkeypatch):
    library, unknown = str(uuid.uuid4()), str(uuid.uuid4())
    from app.services.sessions import media_refs

    monkeypatch.setattr(media_refs, "resolve", lambda _db, _user, _sid, refs: [
        {"ref": r, "url": "https://cdn.test/f.png", "kind": "image", "host": "cdn.test", "name": "f.png"}
        for r in refs if r == library
    ])
    chat = _view(db, make_user(db), [ChatMessage(
        type=MessageType.agent, timestamp=NOW,
        content=f"![f]({library}) and ![g](<{unknown}>) and ![h](1a2b3c4d:2) and [site](https://tea.test)",
    )])
    (message,) = chat.messages
    assert message.content == (
        "![f](00000001:0) and ![g](00000000:0) and ![h](00000000:0) and [site](https://tea.test)")
    assert [(f.ref, f.url) for f in message.files] == [("00000001:0", "https://cdn.test/f.png")]
    assert library not in chat.model_dump_json() and unknown not in chat.model_dump_json()


# --- deletion ---------------------------------------------------------------- #
def test_a_deleted_chat_takes_its_links_with_it(seed):
    """Committed rows on their own engine: ADK deletes on its own connection."""
    from sqlalchemy.orm import Session

    from app.models.user import User
    from app.services.adk_session import delete_all_user_sessions, delete_session
    from tests.support.concurrency import race_engine

    with Session(race_engine(), expire_on_commit=False) as session:
        user = make_user(session)
        session.commit()
        try:
            one, two, three = seed(user), seed(user), seed(user)
            for sid in (one, two, three):
                service.create_link(session, user.id, sid)

            def left() -> set[str]:
                session.rollback()
                return {r.session_id for r in session.query(ChatShareLink).filter_by(user_id=user.id)}

            assert asyncio.run(delete_session(user.id, one)) is True
            assert left() == {two, three}
            asyncio.run(delete_all_user_sessions(user.id))
            assert left() == set()
        finally:
            session.execute(text("DELETE FROM studio_deletions WHERE user_id = :u"), {"u": user.id})
            session.query(User).filter(User.id == user.id).delete()
            session.commit()
