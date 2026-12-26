"""On the database: the chat's ``published`` and ``share`` actions run the MCP
operations' own bodies (``published_post_ops.edit``, ``review_link_ops``) as the user's own chat.

* edit: the one delivery that takes an edit is changed on Facebook, then in Postory — with AI-app publishing
  switched off too (the in-app gate, as a Studio publish); two such accounts ask which, and the named account is
  the one edited; an X post says why it takes none, with the post's link; a model-written text never replaces
  a post longer than the preview the chat saw;
* comment: queued on every account the card's post went out on, by Publish now too, a refusal said with its
  reason, and stopped again;
* delete: nothing is deleted, the reply gives the post's links;
* share: a preview link made once and answered again; a review link answered again on an unchanged draft, new
  once it changed, revoked with its comments kept; the status read with the client's comments as data; an
  archived post and an unsaved board post refused in the chat's words.
Only Graph's HTTP is stubbed (respx); no model call: ``_said`` fills the slots itself."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest

from app.agents.graph.agent_v2 import post_link_adapters as pla
from app.agents.graph.agent_v2.actions import PublishedAction, ShareAction
from app.models.platform_deletion import PlatformDeletion
from app.models.post import Post
from app.models.post_review import PostReviewComment
from app.models.scheduled_post import ScheduledPost
from tests.factories import make_connection, make_post, make_scheduled_post, make_user, make_x_connection
from tests.support.fakes.http import mock_http  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

GRAPH = "graph.facebook.com"
V = "/v25.0"
SCOPES = "pages_show_list pages_manage_posts pages_manage_engagement pages_read_engagement"


@pytest.fixture(autouse=True)
def plain_said(monkeypatch):
    async def said(state, text, verbatim=None):
        for slot, value in (verbatim or {}).items():
            text = text.replace(slot, value)
        return text

    monkeypatch.setattr(pla, "_said", said)


def _page(db, user, page: str, name: str):
    return make_connection(db, user, platform="facebook", platform_user_id=page, platform_username=name,
                           access_token="page-tok", refresh_token="user-tok", granted_scopes=SCOPES)


def _published(db, user, conn, post, pid: str, text: str = "Old text", published_at=None, **extra):
    return make_scheduled_post(db, user, post, conn, status="published", platform_post_ids=[pid],
                               platform_post_id=pid, published_part_count=1,
                               published_at=published_at or datetime.now(timezone.utc),
                               resolved_parts=[{"text": text, "media_ids": []}], **extra)


def _ctx(user, posts=None):
    return SimpleNamespace(state={"_user_id": str(user.id), "_timezone": "UTC", "posts": posts or []},
                           invocation_id="inv")


def _run(gen) -> list:
    async def go():
        return [item async for item in gen]
    return asyncio.run(go())


def _edit(user, post, text="New text", **fields):
    action = PublishedAction(kind="published", op="edit", target=f"cal:{post.id}", text=text, quote="q", **fields)
    [result] = _run(pla.run_published(_ctx(user), action, {}))
    return result


@pytest.fixture()
def admin(db, fake_redis):  # noqa: F811 — Facebook is a preview network: an admin's
    user = make_user(db, is_admin=True)
    page = _page(db, user, "1000", "Reverie Studio")
    db.commit()
    return user, page


# --------------------------------------------------------------------------- #
# published edit / delete
# --------------------------------------------------------------------------- #
def test_the_one_editable_delivery_is_edited_with_ai_app_publishing_off(db, monkeypatch, admin, mock_http):  # noqa: F811
    from app.config import settings

    user, page = admin
    x = make_x_connection(db, user)
    post = make_post(db, user, content="Old text", status="archived", social_connection_id=page.id)
    row = _published(db, user, page, post, "1000_1", platform_post_url="https://www.facebook.com/p/1")
    _published(db, user, x, post, "55")  # X takes no edit: no choice to make
    db.commit()
    graph = mock_http.route(method="POST", host=GRAPH, path=f"{V}/1000_1").mock(
        return_value=httpx.Response(200, json={"success": True}))
    # The AI-app switch governs outside apps; the user's own chat passes the in-app gate.
    monkeypatch.setattr(settings, "mcp_publish_enabled", False)

    result = _edit(user, post, their_words=True)

    assert result.ok and result.noop
    assert "Changed the text of that post on Facebook Reverie Studio" in result.text
    assert "https://www.facebook.com/p/1" in result.text
    assert json.loads(graph.calls.last.request.content) == {"message": "New text"}
    db.expire_all()
    assert db.get(ScheduledPost, row.id).resolved_parts[0]["text"] == "New text"


def test_two_editable_accounts_ask_which_and_the_named_one_is_edited(db, admin, mock_http):  # noqa: F811
    user, page = admin
    other = _page(db, user, "2000", "Second")
    post = make_post(db, user, content="Old text", status="archived", social_connection_id=page.id)
    _published(db, user, page, post, "1000_1")
    second = _published(db, user, other, post, "2000_1")
    db.commit()
    graph = mock_http.route(method="POST", host=GRAPH, path=f"{V}/2000_1").mock(
        return_value=httpx.Response(200, json={"success": True}))

    asked = _edit(user, post, their_words=True)
    assert not asked.ok and asked.code == "delivery_choice_required"
    assert "Facebook Reverie Studio" in asked.text and "Facebook Second" in asked.text and "Which one?" in asked.text
    assert not graph.called

    done = _edit(user, post, their_words=True, account=str(other.id))
    assert done.ok and "Facebook Second" in done.text and graph.call_count == 1
    db.expire_all()
    assert db.get(ScheduledPost, second.id).resolved_parts[0]["text"] == "New text"

    elsewhere = _edit(user, post, their_words=True, account=str(make_x_connection(db, user).id))
    assert elsewhere.code == "not_on_account" and graph.call_count == 1


def test_an_x_post_says_why_with_its_link_and_a_draft_never_went_out(db, fake_redis):  # noqa: F811
    user = make_user(db)
    x = make_x_connection(db, user, platform_username="me")
    post = make_post(db, user, content="X post", status="archived", social_connection_id=x.id)
    _published(db, user, x, post, "55")
    draft = make_post(db, user, content="Never sent", social_connection_id=x.id)
    db.commit()

    nope = _edit(user, post, text="New", their_words=False)
    assert nope.code == "not_editable" and "X @me:" in nope.text and str(post.id) in nope.text
    never = _edit(user, draft, text="New")
    assert never.code == "not_editable" and "never went out" in never.text


def test_a_written_text_never_replaces_a_post_longer_than_the_preview(db, admin, mock_http):  # noqa: F811
    user, page = admin
    long_text = "word " * 100  # 500 characters: the chat saw 300
    post = make_post(db, user, content=long_text, status="archived", social_connection_id=page.id)
    _published(db, user, page, post, "1000_1", text=long_text)
    db.commit()
    graph = mock_http.route(method="POST", host=GRAPH, path=f"{V}/1000_1").mock(
        return_value=httpx.Response(200, json={"success": True}))

    refused = _edit(user, post, text="word word fixed", their_words=False)
    assert refused.code == "unseen_text" and "whole new text" in refused.text and not graph.called
    assert _edit(user, post, text="All new words", their_words=True).ok and graph.call_count == 1


def test_a_delete_from_the_network_deletes_nothing_and_gives_the_links(db, admin, mock_http):  # noqa: F811
    user, page = admin
    post = make_post(db, user, content="Old text", status="archived", social_connection_id=page.id)
    row = _published(db, user, page, post, "1000_1", platform_post_url="https://www.facebook.com/p/1")
    db.commit()
    action = PublishedAction(kind="published", op="delete", target=f"cal:{post.id}")

    [result] = _run(pla.run_published(_ctx(user), action, {}))

    assert result.ok and "only you can" in result.text
    assert str(post.id) in result.text and "On Facebook Reverie Studio: https://www.facebook.com/p/1" in result.text
    db.expire_all()
    assert db.get(ScheduledPost, row.id).status == "published"
    assert db.query(PlatformDeletion).count() == 0
    # Another user's post: the Published list, never its links.
    [foreign] = _run(pla.run_published(_ctx(make_user(db)), action, {}))
    assert "status=published" in foreign.text and "facebook.com" not in foreign.text


# --------------------------------------------------------------------------- #
# share
# --------------------------------------------------------------------------- #
def _share(user, post, op, posts=None, target=None):
    action = ShareAction(kind="share", op=op, target=target or f"cal:{post.id}", quote="q")
    [result] = _run(pla.run_share(_ctx(user, posts), action, {}))
    return result


def test_the_chat_is_made_public_read_and_private_again(db):
    """The agent's ask goes through the Share dialog's own service, on this chat alone."""
    user = make_user(db)
    db.commit()
    ctx = _ctx(user)
    ctx.session = SimpleNamespace(id="chat-1")

    def ask(op):
        [result] = _run(pla.run_share(ctx, ShareAction(kind="share", op=op, quote="q"), {}))
        assert result.ok
        return result.text

    assert "private" in ask("chat_status")
    made = ask("chat")
    url = next(word for word in made.split() if "/share/" in word)
    assert url in ask("chat") and url in ask("chat_status")
    assert "no longer opens" in ask("revoke_chat")
    assert "nothing changed" in ask("revoke_chat")


def test_preview_and_review_links_are_made_answered_again_revoked_and_read(db, fake_redis):  # noqa: F811
    user = make_user(db)
    x = make_x_connection(db, user, platform_user_id="1", platform_username="acme_x")
    post = make_post(db, user, content="Launch day copy", social_connection_id=x.id)
    db.commit()

    preview = _share(user, post, "preview")
    assert preview.ok and "/p/" in preview.text
    url = preview.text.split("/p/", 1)[1].split()[0]
    again = _share(user, post, "preview")
    assert "same one" in again.text and url in again.text

    first = _share(user, post, "review")
    assert first.ok and "/r/" in first.text and "send it to your client" in first.text
    token = first.text.split("/r/", 1)[1].split()[0]
    second = _share(user, post, "review")
    assert "the same link" in second.text and token in second.text

    status = _share(user, post, "review_status")
    assert "isn't approved yet" in status.text and "No comments" in status.text

    from app.models.post_review import PostReviewRequest

    request = db.query(PostReviewRequest).filter(PostReviewRequest.post_id == post.id).one()
    db.add(PostReviewComment(request_id=request.id, author_name="Ann", body="Please add the date",
                             created_at=datetime.now(timezone.utc)))
    request.status, request.decided_at = "changes_requested", datetime.now(timezone.utc)
    db.commit()
    read = _share(user, post, "review_status")
    assert "asked for changes" in read.text and "- Ann" in read.text and "“Please add the date”" in read.text

    db.query(Post).filter(Post.id == post.id).update({"content": "Launch day copy, edited"})
    db.commit()
    changed = _share(user, post, "review")
    assert "previous link no longer opens" in changed.text and token not in changed.text

    revoked = _share(user, post, "revoke_review")
    assert "no longer opens" in revoked.text and "comments stay" in revoked.text
    assert "nothing changed" in _share(user, post, "revoke_review").text
    assert "no longer opens" in _share(user, post, "revoke_preview").text


def test_an_archived_post_and_an_unsaved_board_post_are_refused_in_the_chats_words(db, fake_redis):  # noqa: F811
    user = make_user(db)
    x = make_x_connection(db, user)
    archived = make_post(db, user, content="Old", status="archived", social_connection_id=x.id)
    db.commit()

    refused = _share(user, archived, "review")
    assert not refused.ok and refused.code == "review_not_a_draft"
    assert "restore it first" in refused.text or "duplicate it" in refused.text

    board = [{"id": "b1", "post": "Unsaved"}]
    unsaved = _share(user, archived, "review", posts=board, target="1")
    assert unsaved.code == "not_saved" and "save it to your drafts" in unsaved.text
    other = _share(make_user(db), archived, "review")
    assert other.code == "not_found"


def test_a_sent_post_older_than_a_page_of_newer_drafts_is_found_as_published(db, fake_redis):  # noqa: F811
    """"Change my last sent post": find_calendar_posts status published read All's one page, the newest drafts
    first, so a post sent before 12 newer drafts was never found (live 11-30); the Published query finds it."""
    from datetime import timedelta

    from app.services.post_finder import find_posts

    user = make_user(db)
    x = make_x_connection(db, user)
    sent = make_post(db, user, content="Sent a week ago", status="archived", social_connection_id=x.id)
    _published(db, user, x, sent, "77", published_at=datetime.now(timezone.utc) - timedelta(days=7))
    for i in range(14):
        make_post(db, user, content=f"Draft {i}", social_connection_id=x.id)
    db.commit()

    for accounts in ([], [str(x.id)]):
        items, matched = find_posts(db, user, connection_ids=accounts, statuses=["published"])
        assert [(i["post_id"], i["kind"]) for i in items] == [(str(sent.id), "published")], accounts
    drafts, _ = find_posts(db, user, statuses=["draft"])
    assert len(drafts) == 12 and all(i["kind"] == "draft" for i in drafts)


def test_a_found_published_post_carries_its_link_per_account(db, fake_redis):  # noqa: F811
    """The tool result had no link, so the chat said a sent post has none. One network; several
    accounts; a copy deleted from its network; YouTube (``limited_use``): its own link never goes into a tool
    result, its page in Postory does."""
    from app.agents.graph.agent_v2 import tools
    from app.mcp.links import draft_url
    from tests.factories import make_threads_connection

    user = make_user(db)
    x, threads = make_x_connection(db, user), make_threads_connection(db, user)
    youtube = make_connection(db, user, platform="youtube")
    plain, several, limited, gone, draft = (
        make_post(db, user, content=c, status="archived", social_connection_id=x.id)
        for c in ("plain one", "several two", "limited three", "gone four", "draft five"))
    draft.status = "draft"
    _published(db, user, x, plain, "1", platform_post_url="https://x.com/me/status/1")
    _published(db, user, x, several, "2", platform_post_url="https://x.com/me/status/2")
    _published(db, user, threads, several, "3", platform_post_url="https://threads.net/@me/post/3")
    _published(db, user, youtube, limited, "vid4", platform_post_url="https://youtu.be/vid4")
    deleted = _published(db, user, x, gone, "5", platform_post_url="https://x.com/me/status/5")
    db.add(PlatformDeletion(user_id=user.id, post_id=gone.id, delivery_kind="scheduled", delivery_id=deleted.id,
                            social_connection_id=x.id, platform="x", platform_post_id="5", part_index=0,
                            status="deleted"))
    db.commit()

    def account(conn):
        return {"id": str(conn.id), "platform": conn.platform, "username": conn.platform_username}

    from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
    ctx = _ctx(user)
    ctx.state[CONNECTED_ACCOUNTS_KEY] = [account(x), account(threads), account(youtube)]
    out = asyncio.run(tools.find_calendar_posts(ctx))
    by_ref = {p["ref"]: p.get("links") for p in out["posts"]}

    assert by_ref[f"cal:{plain.id}"] == [{"account": f"X @{x.platform_username}", "link": "https://x.com/me/status/1"}]
    assert {e["link"] for e in by_ref[f"cal:{several.id}"]} == {
        "https://x.com/me/status/2", "https://threads.net/@me/post/3"}
    assert len({e["account"] for e in by_ref[f"cal:{several.id}"]}) == 2
    assert [e["link"] for e in by_ref[f"cal:{limited.id}"]] == [draft_url(limited.id)]
    assert "vid4" not in json.dumps(out)
    assert by_ref[f"cal:{gone.id}"] == [{"account": f"X @{x.platform_username}", "deleted": True}]
    assert by_ref[f"cal:{draft.id}"] is None


def test_a_comment_goes_under_the_post_its_card_went_out_as_and_is_stopped(db, fake_redis):  # noqa: F811
    from tests.factories import make_publish_task

    user = make_user(db, is_admin=True)
    x, linkedin = make_x_connection(db, user), make_connection(db, user, platform="linkedin")
    post, shadow = make_post(db, user, status="archived"), make_post(db, user)
    row = make_publish_task(db, user, post=post, connection=x, status="success", platform="x", platform_post_id="1",
                            platform_post_ids=["1"], published_part_count=1, completed_at=datetime.now(timezone.utc),
                            resolved_parts=[{"text": "Hi", "media_ids": []}])
    _published(db, user, linkedin, post, "2")
    db.commit()
    card = {"id": "p1", "post": "Hi", "saved_draft_id": str(post.id), "db_post_id": str(shadow.id)}

    def act(op, **fields):
        action = PublishedAction(kind="published", op=op, target="1", quote="q", **fields)
        [result] = _run(pla.run_published(_ctx(user, [card]), action, {}))
        db.expire_all()
        return result, [p["text"] for p in db.get(type(row), row.id).resolved_parts]

    done, parts = act("comment", text="https://example.com", delay_minutes=30)
    assert done.ok and parts == ["Hi", "https://example.com"]
    assert "goes out under" in done.text and "Not added on LinkedIn" in done.text
    stopped, parts = act("stop")
    assert stopped.ok and "won't go out" in stopped.text and parts == ["Hi"]
    none, parts = act("comment", text="a", accounts=[str(linkedin.id)])
    assert not none.ok and none.code == "comment_not_possible" and "LinkedIn" in none.text and parts == ["Hi"]


def test_a_part_added_to_a_post_that_is_live_is_sent_back_to_the_comment(db):
    """The chat answered "updated" to "add a comment with this link in 30 minutes": the post had gone out by
    Publish now, and only its card had changed."""
    from app.agents.graph.agent_v2.actions import ThreadAction
    from app.agents.graph.agent_v2.nodes import BOARD_LOCKS_KEY
    from app.agents.graph.agent_v2.validate import check_thread
    from app.services.sessions.card_issues import board_locks
    from tests.factories import make_publish_task

    user = make_user(db)
    x, threads = make_x_connection(db, user), make_connection(db, user, platform="threads")
    post = make_post(db, user, status="archived")
    make_publish_task(db, user, post=post, connection=x, status="success", platform="x")
    db.commit()
    card = {"id": "p1", "post": "Hi", "saved_draft_id": str(post.id), "connection_id": str(x.id),
            "per_connection_settings": {str(x.id): {"target": True}}}
    add = ThreadAction(kind="thread", target="1", quote="q", ops=[{"op": "add", "text": "https://example.com"}])

    def codes(card):
        state = {"_user_id": str(user.id), "posts": [card], BOARD_LOCKS_KEY: board_locks(db, user, [card])}
        return [e["code"] for e in check_thread(state, 1, add, [add])]

    assert codes(card) == ["already_out"]
    half = {**card, "per_connection_settings": {**card["per_connection_settings"], str(threads.id): {"target": True}}}
    assert "already_out" not in codes(half)  # one account is still to go: the card is its draft
