"""A saved post brought into a chat (``draft_ids``, a pasted link): its card linked to the post, its media numbered,
the user's own versions kept, links that open nothing said as facts, and the routes behind the composer's tile."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.config import settings
from app.models.chat_attachment import ChatAttachment
from app.models.media_asset import MediaAsset
from app.services.chat_attachments import registry
from app.services.images import post_chat
from app.services.posts import post_link
from app.services.sessions import attached_posts
from app.services.sessions.messages import invalidate_messages_cache
from app.services.sessions.post_updates import OWN_VERSIONS_KEY
from tests.factories import make_connection, make_credit_purchase, make_post, make_post_media, make_thread_post
from tests.factories.adk_sessions import fake_adk, make_session_state  # noqa: F401
from tests.integration.api.test_chat_photo_turns import clear_slot, runner_writes_user_event, send
from tests.support.fakes.redis import fake_redis  # noqa: F401

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _graph_dispatch(monkeypatch):
    from tests.support.turns import record_turns

    monkeypatch.setattr(settings, "studio_stub_turn", False)
    return record_turns(monkeypatch)


@pytest.fixture()
def sessions_table(db):
    db.execute(text(
        "CREATE TABLE IF NOT EXISTS sessions (app_name VARCHAR(128) NOT NULL, user_id VARCHAR(128) NOT NULL, "
        "id VARCHAR(128) NOT NULL, state JSONB NOT NULL, create_time TIMESTAMP NOT NULL, "
        "update_time TIMESTAMP NOT NULL, PRIMARY KEY (app_name, user_id, id))"
    ))

    def save(user, sid, state, *, at=None):
        db.execute(text("INSERT INTO sessions VALUES ('postory', :u, :i, CAST(:s AS JSONB), :t, :t)"),
                   {"u": str(user.id), "i": sid, "s": json.dumps(state, default=str),
                    "t": at or datetime.now(timezone.utc).replace(tzinfo=None)})
        db.commit()

    return save


def asset(db, user, kind="video", mime="video/mp4", key=None) -> MediaAsset:
    key = key or f"{user.id}/library/{uuid.uuid4()}"
    row = MediaAsset(id=uuid.uuid4(), user_id=user.id, r2_key=key, public_url=f"http://media/{key}", media_type=kind,
                     mime_type=mime, file_size=100, file_name="f", width=4, height=4, source="upload")
    db.add(row)
    db.commit()
    return row


def image_asset(db, user) -> MediaAsset:
    """A library image already sent to a chat once: its copy is reused, no storage read."""
    row = asset(db, user, "image", "image/jpeg")
    db.add(ChatAttachment(id=uuid.uuid4(), user_id=user.id, source_asset_id=row.id, r2_key=row.r2_key, incoming_key="",
                          public_url=row.public_url, mime_type="image/jpeg", file_size=100, width=4, height=4,
                          status="uploaded"))
    db.commit()
    return row


def link(post, page="calendar") -> str:
    return f"{settings.frontend_url}/{page}?focus={post.id}"


def meta(fake_adk, user, sid) -> dict:
    return fake_adk.raw_state(user.id, sid)[registry.PENDING_TURN_META_KEY]


# --------------------------------------------------------------------------- the link


def test_a_link_is_ours_by_host_and_page():
    post_id = uuid.uuid4()
    ours = settings.frontend_url
    for url in (f"{ours}/calendar?focus={post_id}", f"{ours}/uk/calendar?view=list&focus={post_id}",
                f"{ours}/drafts?focus={post_id}", f"{ours}/posts?focus={post_id}"):
        assert post_link.parse(url).post_id == post_id, url
    assert post_link.parse(f"{ours}/p/abcdefgh").token == "abcdefgh"
    for url in (f"https://evil.example/calendar?focus={post_id}", f"{ours}/calendar", f"{ours}/calendar?focus=nope",
                f"{ours}.evil.example/calendar?focus={post_id}", f"{ours}/settings?focus={post_id}", "", "hello"):
        assert post_link.parse(url) is None, url
    typed = f"shorten ({ours}/calendar?focus={post_id}), and {ours}/calendar?focus={post_id}."
    assert [found.post_id for found in post_link.links_in(typed)] == [post_id]


# --------------------------------------------------------------------------- the send


def test_a_draft_opens_as_its_own_card_and_never_twice(client, db, fake_adk, user, as_user, fake_redis):
    make_credit_purchase(db, user)
    post = make_thread_post(db, user, parts=("Part one", "Part two"))
    video = asset(db, user)
    media = make_post_media(db, post, media_type="video", asset_id=video.id)
    picture = make_post_media(db, post, media_type="image", mime_type="image/jpeg", position=1,
                              asset_id=image_asset(db, user).id)
    make_post_media(db, post, media_type="image", mime_type="image/gif", position=2,
                    asset_id=asset(db, user, "image", "image/gif").id)
    db.commit()
    sid = fake_adk.seed(user.id, state=make_session_state())

    sent = send(client, sid, as_user, message="make it shorter", draft_ids=[str(post.id)])
    assert sent.status_code == 200, sent.text
    state = fake_adk.raw_state(user.id, sid)
    [card] = state["posts"]
    assert card["saved_draft_id"] == str(post.id) and card["parts"] == ["Part one", "Part two"]
    assert card["saved_revision"] == card["updated_at"] and state["selected_post_id"] == card["id"]
    # The video and the photo are the chat's files 1 and 2, of the post's own media; the GIF cannot be one.
    assert [(e["n"], e["source_media_id"], e["source_asset_id"]) for e in state[registry.REGISTRY_KEY]] == [
        (1, str(media.id), str(video.id)), (2, str(picture.id), str(picture.asset_id))]
    assert meta(fake_adk, user, sid)["posts"] == [{
        "id": str(post.id), "board_id": card["id"], "text": "Part one", "media_url": video.public_url,
        "media_type": "video"}]
    assert "photos" not in meta(fake_adk, user, sid)  # not files the user sent

    runner_writes_user_event(fake_adk, user.id, sid, "make it shorter")
    invalidate_messages_cache(sid)
    [bubble] = [m for m in client.get(f"/api/sessions/{sid}", headers=as_user).json()["messages"] if m["type"] == "user"]
    assert [(p["id"], p["board_post_id"]) for p in bubble["attached_posts"]] == [(str(post.id), card["id"])]

    # Again, by its link this time: the same card, the same files.
    clear_slot(user, sid)
    assert send(client, sid, as_user, message=f"and {link(post)} in Spanish").status_code == 200
    state = fake_adk.raw_state(user.id, sid)
    assert [p["id"] for p in state["posts"]] == [card["id"]] and len(state[registry.REGISTRY_KEY]) == 2
    assert meta(fake_adk, user, sid)["posts"][0]["board_id"] == card["id"]


def test_a_new_file_under_the_same_media_is_a_new_chat_file(client, db, fake_adk, user, as_user, fake_redis):
    """A sync can put another file under a media id: the chat's older copy, and what it saw on it, is not it."""
    make_credit_purchase(db, user)
    post = make_post(db, user)
    media = make_post_media(db, post, media_type="video", asset_id=asset(db, user).id)
    db.commit()
    sid = fake_adk.seed(user.id, state=make_session_state())
    assert send(client, sid, as_user, message="hi", draft_ids=[str(post.id)]).status_code == 200
    clear_slot(user, sid)
    media.asset_id = asset(db, user).id
    db.commit()
    assert send(client, sid, as_user, message="hi", draft_ids=[str(post.id)]).status_code == 200
    files = fake_adk.raw_state(user.id, sid)[registry.REGISTRY_KEY]
    assert [(e["n"], e["source_media_id"]) for e in files] == [(1, str(media.id)), (2, str(media.id))]
    assert files[1]["source_asset_id"] == str(media.asset_id)


def test_links_that_open_nothing_are_facts_and_a_button_takes_no_post(
    client, db, fake_adk, user, second_user, as_user, fake_redis,
):
    make_credit_purchase(db, user)
    archived, theirs = make_post(db, user, content="Old news", status="archived"), make_post(db, second_user)
    db.commit()
    sid = fake_adk.seed(user.id, state=make_session_state())
    said = send(client, sid, as_user, message=f"look at {link(archived)} and {link(theirs)}")
    assert said.status_code == 200, said.text
    state = fake_adk.raw_state(user.id, sid)
    assert state["posts"] == [] and "posts" not in meta(fake_adk, user, sid)
    assert meta(fake_adk, user, sid)["post_links"] == [
        {"url": link(archived), "post_id": str(archived.id), "status": "archived", "text": "Old news"},
        {"url": link(theirs)}]

    clear_slot(user, sid)
    assert send(client, sid, as_user, draft_ids=[str(theirs.id)], message="x").status_code == 200
    assert fake_adk.raw_state(user.id, sid)["posts"] == []
    assert send(client, sid, as_user, draft_ids=[str(archived.id)], intent="recreate").status_code == 422


def test_a_post_this_chat_archived_comes_back_under_its_own_card(db, user):
    post = make_post(db, user)
    db.commit()
    old = {"id": "card-1", "post": "x", "saved_draft_id": str(post.id), "restore_index": 0}
    history = {"id": "h", "original_post_id": "card-1", "saved_draft_id": str(post.id)}
    out = attached_posts.attach(db, user, {"posts": [], "archived_posts": [old, history]}, [post.id], None)
    assert [p["id"] for p in out.delta["posts"]] == ["card-1"] and out.delta["archived_posts"] == [history]


# --------------------------------------------------------------------------- the user's own versions


def test_only_a_version_a_chat_wrote_and_nobody_changed_is_the_ais(db, user, sessions_table):
    mine, other = make_connection(db, user, platform="x"), make_connection(db, user, platform="linkedin")
    post = make_post(db, user, social_connection_id=mine.id, per_connection_settings={
        str(other.id): {"target": True, "content_override": "Written for LinkedIn"}})
    db.commit()
    key = str(other.id)
    # No chat holds it: typed in the calendar.
    assert attached_posts.linked_card(db, user.id, post)[OWN_VERSIONS_KEY] == [key]

    def held(sid, words, **over):
        sessions_table(user, sid, {"session_name": sid, "posts": [{
            "id": sid, "saved_draft_id": str(post.id),
            "per_connection_settings": {key: {"target": True, "content_override": words}}, **over}]})

    held("ai", "Written for LinkedIn")
    assert OWN_VERSIONS_KEY not in attached_posts.linked_card(db, user.id, post)
    # Another chat where it reads differently, or is marked: not the AI's alone.
    held("older", "An older text")
    assert attached_posts.linked_card(db, user.id, post)[OWN_VERSIONS_KEY] == [key]


def test_a_version_the_calendar_changed_during_chat_work_stays_the_users():
    from app.services.sessions.draft_pull import digest, pull_drafts

    account = str(uuid.uuid4())

    def fields(words):
        return {"id": "d", "parts": ["Shared"], "part_delays": None, "social_connection_id": None,
                "per_connection_settings": {account: {"target": True, "content_override": words}}}

    card = {"id": "c", "post": "The chat's unsaved text", "saved_draft_id": "d", "updated_at": "2", "saved_revision": "1",
            "draft_seen": {"id": "d", "digest": digest(fields("old"))},
            "per_connection_settings": fields("old")["per_connection_settings"]}
    [post], archived, pulled = pull_drafts({"posts": [card]}, {"c": fields("typed by hand")}, now="3")
    assert pulled == ["c"] and archived and post[OWN_VERSIONS_KEY] == [account]


# --------------------------------------------------------------------------- the routes


def test_the_tile_and_the_chats_of_a_post(client, db, user, second_user, as_user, sessions_table):
    post = make_post(db, user, content="  A draft \n with words ")
    theirs = make_post(db, second_user)
    db.commit()
    found = client.get("/api/posts/resolve-link", params={"url": link(post)}, headers=as_user)
    assert found.json() == {"id": str(post.id), "status": "draft", "text": "A draft with words", "media_url": None,
                            "media_type": None, "attachable": True}
    assert client.get(f"/api/posts/{post.id}/attached", headers=as_user).json() == found.json()
    for path, params in (("resolve-link", {"url": link(theirs)}), ("resolve-link", {"url": "https://example.com"}),
                         (f"{theirs.id}/attached", {}), (f"{theirs.id}/chats", {})):
        refused = client.get(f"/api/posts/{path}", params=params, headers=as_user)
        assert (refused.status_code, refused.json()["code"]) == (404, "post_link_not_found"), path

    holds = {"id": "c", "saved_draft_id": str(post.id)}
    sessions_table(user, "older", {"session_name": "Older", "posts": [holds]}, at=datetime(2026, 12, 1))
    sessions_table(user, "newer", {"session_name": "Newer", "posts": [holds]}, at=datetime(2026, 12, 2))
    sessions_table(user, "gone", {"session_name": "Gone", "posts": [], "archived_posts": [holds]})
    chats = client.get(f"/api/posts/{post.id}/chats", headers=as_user).json()["chats"]
    assert [(c["id"], c["name"]) for c in chats] == [("newer", "Newer"), ("older", "Older")]
    assert chats[0]["updated_at"].endswith(("Z", "+00:00"))
    assert post_chat.chat_of_post(db, user.id, post.id)[0] == "newer"


# --------------------------------------------------------------------------- the agent


def test_the_agent_reads_the_posts_photos_itself_and_never_its_video(monkeypatch):
    from app.agents.graph.agent_v2 import nodes
    from app.agents.graph.agent_v2.prompt import attached_posts_facts
    from app.agents.graph.pipeline.post_media import POST_MEDIA_KEY

    def entry(n, mime):
        return {"n": n, "id": f"f{n}", "url": "u", "mime": mime, "r2_key": "k"}

    state = {
        "_turn_message": "fix the typo", "posts": [{"id": "x", "post": "a"}, {"id": "b", "post": "b"}],
        registry.REGISTRY_KEY: [entry(1, "image/jpeg"), entry(2, "video/mp4"), entry(3, "image/jpeg")],
        registry.TURN_META_KEY: {"posts": [{"id": "d", "board_id": "b"}],
                                 "post_links": [{"url": "L1", "post_id": "p", "status": "published", "text": "Hi"},
                                                {"url": "L2"}]},
        POST_MEDIA_KEY: {"b": [{"id": "m1", "type": "image", "chat_id": "f1", "chat_ids": ["f1"]},
                               {"id": "m2", "type": "video", "chat_id": "f2", "chat_ids": ["f2"]}]},
    }
    assert [e["n"] for e in nodes.attached_photos(state)] == [1]
    facts = attached_posts_facts(state)
    assert "[2], media: image, chat photo 1; video, chat video 2" in facts
    assert "L1: their published post cal:p: Hi" in facts and "L2: no post of theirs" in facts
    assert attached_posts_facts({"posts": state["posts"]}) == ""


def test_our_own_link_is_read_from_the_database_never_fetched(db, user, monkeypatch):
    from app.agents.graph.pipeline import context, priced_links, saved_post_link

    post = make_thread_post(db, user, parts=("One", "Two"))
    db.commit()
    monkeypatch.setattr(priced_links, "read", lambda *a, **k: pytest.fail("fetched"))
    ctx = SimpleNamespace(state={"_user_id": str(user.id)}, invocation_id="i", session=None)
    assert asyncio.run(context.read_turn_link(ctx, link(post))) is None
    assert ctx.state["_parsed_content"].endswith("One\n\nTwo") and f"cal:{post.id}" in ctx.state["_parsed_content"]
    gone = f"{settings.frontend_url}/calendar?focus={uuid.uuid4()}"
    assert asyncio.run(context.read_turn_link(ctx, gone)) == saved_post_link.NOT_FOUND
