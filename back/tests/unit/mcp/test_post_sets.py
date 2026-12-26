"""Sets: the snapshot's allowlist, a draft started
from a Set on MCP, the API v1 and the web, by presence, with its dropped
accounts, its Auto-plug only for a publishing caller, one commit, and the
refusals (name taken, cap, too many accounts, every account gone)."""

from __future__ import annotations

import json
import uuid
from uuid import UUID

import httpx
import pytest
from fastmcp.exceptions import ToolError

from app.mcp.draft_inputs import MAX_DRAFT_ACCOUNTS
from app.models.post import Post
from app.models.post_set import MAX_SET_ACCOUNTS, MAX_SETS_PER_USER, PostSet
from app.services import api_keys, post_labels, post_sets
from app.services.post_variants import CONTENT_OVERRIDE_KEY, KEPT_FROM_KEY, TARGET_KEY
from tests.factories import (
    make_bluesky_connection,
    make_connection,
    make_post,
    make_threads_connection,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db


def _error(raised) -> dict:
    return json.loads(str(raised.value))


@pytest.fixture()
def three(db, monkeypatch, fake_redis):
    """A user with X (the default account), Threads and Bluesky."""
    user = make_user(db)
    x = make_x_connection(db, user, platform_user_id="1", platform_username="me_x")
    threads = make_threads_connection(db, user, platform_user_id="2", platform_username="me_t")
    bsky = make_bluesky_connection(db, user, platform_user_id="3", platform_username="me.bsky.social")
    user.mcp_default_connection_id = x.id
    db.commit()
    return user, x, threads, bsky


def _set_row(db, user, name: str, accounts, **content) -> PostSet:
    row = PostSet(
        user_id=user.id,
        name=name,
        content={
            "version": 1,
            "accounts": [
                {"connection_id": str(c.id), "platform": c.platform, "handle": c.platform_username,
                 "settings": settings}
                for c, settings in accounts
            ],
            **content,
        },
    )
    db.add(row)
    db.commit()
    return row


def test_the_set_cap_is_the_draft_cap():
    assert MAX_SET_ACCOUNTS == MAX_DRAFT_ACCOUNTS


# --------------------------------------------------------------------------- #
# Snapshot
# --------------------------------------------------------------------------- #
def test_snapshot_keeps_the_allowlist_only(db, three):
    user, x, threads, bsky = three
    youtube = make_connection(db, user, platform="youtube", platform_user_id="4", platform_username="me_yt")
    gone_key = str(uuid.uuid4())
    post = make_post(
        db, user, content="Launch day", social_connection_id=x.id,
        first_comment="Link in here", first_comment_delay_seconds=60,
        plug_min_likes=20, plug_window_minutes=1440, plug_reply="Thanks!", plug_repost=False,
        per_connection_settings={
            str(x.id): {"reply_settings": "following", "community_id": "123"},
            # An own version only (no target mark): still one of the draft's accounts.
            str(threads.id): {CONTENT_OVERRIDE_KEY: "Threads words", "topic_tag": "launch"},
            str(bsky.id): {TARGET_KEY: True, "reply_gate": "nobody"},
            str(youtube.id): {TARGET_KEY: True, "privacy_status": "unlisted",
                              "thumbnail_media_id": str(uuid.uuid4())},
            # A kept entry of an account taken off the draft: not in the Set.
            gone_key: {KEPT_FROM_KEY: str(x.id), "reply_gate": "nobody"},
        },
    )
    label = post_labels.create_label(db, user.id, "launch")
    post_labels.attach(db, user.id, post.id, label.id)

    content = post_sets.snapshot(db, user.id, post)

    ids = [str(acc.connection_id) for acc in content.accounts]
    assert ids[0] == str(x.id) and set(ids) == {str(x.id), str(threads.id), str(bsky.id), str(youtube.id)}
    by_id = {str(acc.connection_id): acc.settings for acc in content.accounts}
    assert by_id[str(x.id)] == {"reply_settings": "following", "community_id": "123"}
    assert by_id[str(threads.id)] == {"topic_tag": "launch"}  # no own text
    assert by_id[str(bsky.id)] == {"reply_gate": "nobody"}  # no target mark
    assert by_id[str(youtube.id)] == {"privacy_status": "unlisted"}  # no media reference
    assert content.parts == ["Launch day"]
    assert (content.first_comment, content.first_comment_delay_seconds) == ("Link in here", 60)
    assert content.labels == ["launch"]
    assert content.plug.plug_min_likes == 20 and content.plug.plug_reply == "Thanks!"


def test_save_refuses_a_taken_name_the_cap_and_too_many_accounts(db, three):
    user, x, *_ = three
    post = make_post(db, user, content="Hi", social_connection_id=x.id)
    db.commit()
    first = post_sets.save_from_post(db, user, post.id, "Personal")
    with pytest.raises(Exception) as taken:
        post_sets.save_from_post(db, user, post.id, "personal")
    assert taken.value.code == "set_name_taken" and taken.value.fields["set_id"] == str(first.id)
    replaced = post_sets.save_from_post(db, user, post.id, "PERSONAL", replace=True)
    assert replaced.id == first.id and replaced.name == "PERSONAL"

    for i in range(MAX_SETS_PER_USER - 1):
        db.add(PostSet(user_id=user.id, name=f"s{i}", content=first.content))
    db.commit()
    with pytest.raises(Exception) as cap:
        post_sets.save_from_post(db, user, post.id, "One more")
    assert cap.value.code == "set_limit_reached"

    others = [make_x_connection(db, user, platform_user_id=f"x{i}", platform_username=f"x{i}") for i in range(11)]
    wide = make_post(db, user, content="Wide", social_connection_id=others[0].id,
                     per_connection_settings={str(c.id): {TARGET_KEY: True} for c in others[1:]})
    db.commit()
    with pytest.raises(Exception) as wide_refused:
        post_sets.snapshot(db, user.id, wide)
    assert wide_refused.value.code == "set_too_many_accounts" and wide_refused.value.fields["accounts"] == 11


# --------------------------------------------------------------------------- #
# MCP
# --------------------------------------------------------------------------- #
async def test_mcp_saves_a_set_and_starts_a_draft_from_it_by_presence(db, monkeypatch, three):
    from app.mcp.tools_drafts import create_draft, get_draft
    from app.mcp.tools_sets import list_sets, save_set

    user, x, threads, bsky = three
    as_caller(monkeypatch, db, user)
    source = await create_draft(
        parts=[{"text": "Template words"}], connection_ids=[str(threads.id), str(bsky.id)],
        topic_tag="launch", first_comment="My newsletter", labels=["launch"],
        network_settings={str(bsky.id): {"reply_gate": "nobody"}},
    )
    saved = await save_set(post_id=source["draft"]["id"], name="Personal")
    assert saved["created"] is True
    listed = (await list_sets())["sets"]
    assert [s["name"] for s in listed] == ["Personal"]
    assert [a["connection_id"] for a in listed[0]["accounts"]] == [str(threads.id), str(bsky.id)]

    # Omitted fields take the Set's: its accounts (not the default X), text, comment, labels, settings.
    body = await create_draft(set="personal")
    draft = (await get_draft(post_id=body["draft"]["id"]))["draft"]
    assert draft["connection_id"] == str(threads.id)
    assert [a["connection_id"] for a in draft["accounts"]] == [str(threads.id), str(bsky.id)]
    assert draft["parts"][0]["text"] == "Template words"
    assert draft["labels"] == ["launch"]
    post = db.get(Post, UUID(body["draft"]["id"]))
    db.refresh(post)
    assert post.first_comment == "My newsletter"
    assert post.per_connection_settings[str(bsky.id)]["reply_gate"] == "nobody"
    assert "dropped_accounts" not in body and "skipped" not in body

    # What the call sends wins: its text, its accounts, its own network setting.
    own = await create_draft(set="Personal", parts=[{"text": "Fresh"}], connection_ids=[str(bsky.id)],
                             network_settings={str(bsky.id): {"reply_gate": "everyone"}}, labels=[])
    mine = db.get(Post, UUID(own["draft"]["id"]))
    assert mine.content == "Fresh" and str(mine.social_connection_id) == str(bsky.id)
    assert (mine.per_connection_settings.get(str(bsky.id)) or {}).get("reply_gate", "everyone") == "everyone"
    assert "labels" not in (await get_draft(post_id=own["draft"]["id"]))["draft"]


async def test_a_set_with_no_text_makes_a_blank_draft(db, monkeypatch, three):
    from app.mcp.tools_drafts import create_draft

    user, x, threads, _ = three
    _set_row(db, user, "Blank", [(threads, {})])
    as_caller(monkeypatch, db, user)
    body = await create_draft(set="Blank")
    post = db.get(Post, UUID(body["draft"]["id"]))
    assert post.content == "" and str(post.social_connection_id) == str(threads.id)


async def test_dropped_and_every_account_gone(db, monkeypatch, three):
    from app.mcp.tools_drafts import create_draft

    user, x, threads, bsky = three
    _set_row(db, user, "Two", [(bsky, {}), (threads, {})], parts=["Hi"])
    as_caller(monkeypatch, db, user)
    bsky_id = str(bsky.id)
    db.delete(bsky)
    db.commit()
    body = await create_draft(set="Two")
    # The next still-connected account leads; the gone one is named.
    assert body["draft"]["connection_id"] == str(threads.id)
    assert [d["connection_id"] for d in body["dropped_accounts"]] == [bsky_id]

    db.delete(threads)
    db.commit()
    with pytest.raises(ToolError) as gone:
        await create_draft(set="Two")
    assert _error(gone)["code"] == "set_accounts_gone"
    # Never the default account.
    assert db.query(Post).filter(Post.user_id == user.id, Post.social_connection_id == x.id).count() == 0


async def test_an_empty_account_list_with_a_set_is_refused(db, monkeypatch, three):
    from app.mcp.tools_drafts import create_draft

    user, x, threads, _ = three
    _set_row(db, user, "One", [(threads, {})], parts=["Hi"])
    as_caller(monkeypatch, db, user)
    with pytest.raises(ToolError) as refused:
        await create_draft(set="One", connection_ids=[])
    assert _error(refused)["code"] == "invalid_argument"


async def test_a_drafts_only_caller_skips_the_plug(db, monkeypatch, three):
    from app.mcp.registry import SCOPE_DRAFTS, SCOPE_READ
    from app.mcp.tools_drafts import create_draft

    user, x, *_ = three
    _set_row(db, user, "Plugged", [(x, {})], parts=["Hi"],
             plug={"plug_min_likes": 20, "plug_window_minutes": 1440, "plug_reply": "Thanks", "plug_repost": False})
    as_caller(monkeypatch, db, user, scopes=[SCOPE_READ, SCOPE_DRAFTS])
    body = await create_draft(set="Plugged")
    assert body["skipped"] == ["auto_plug"]
    post = db.get(Post, UUID(body["draft"]["id"]))
    assert post.plug_min_likes is None


async def test_a_publishing_caller_gets_the_plug_bound_to_its_grant(db, monkeypatch, three):
    from app.mcp.tools_drafts import create_draft

    user, x, *_ = three
    _set_row(db, user, "Plugged", [(x, {})], parts=["Hi"],
             plug={"plug_min_likes": 20, "plug_window_minutes": 1440, "plug_reply": "Thanks", "plug_repost": False})
    as_caller(monkeypatch, db, user)
    if not post_sets.plug_allowed(user):
        pytest.skip("the test user's plan has no Auto-plug")
    body = await create_draft(set="Plugged")
    assert "skipped" not in body
    post = db.get(Post, UUID(body["draft"]["id"]))
    assert post.plug_min_likes == 20 and post.plug_mcp_grant_id is not None


async def test_a_label_failure_rolls_the_whole_draft_back(db, monkeypatch, three):
    from app.mcp.tools_drafts import create_draft

    user, x, threads, _ = three
    _set_row(db, user, "Labelled", [(threads, {})], parts=["Hi"], labels=["launch"])
    as_caller(monkeypatch, db, user)

    def boom(*_a, **_k):
        raise RuntimeError("label write failed")

    real = post_labels.set_labels_by_name
    monkeypatch.setattr(post_labels, "set_labels_by_name", boom)
    key = str(uuid.uuid4())
    with pytest.raises(Exception):
        await create_draft(set="Labelled", idempotency_key=key)
    db.expire_all()
    assert db.query(Post).filter(Post.user_id == user.id).count() == 0
    monkeypatch.setattr(post_labels, "set_labels_by_name", real)  # not undo(): that also lifts the access guard
    body = await create_draft(set="Labelled", idempotency_key=key)
    assert body["draft"]["labels"] == ["launch"]


# --------------------------------------------------------------------------- #
# /api/v1 and the web
# --------------------------------------------------------------------------- #
async def test_rest_sets_and_post_drafts_with_a_set(db, three):
    from app.main import app
    from app.mcp.registry import SCOPE_DRAFTS, SCOPE_READ

    user, x, threads, bsky = three
    post = make_post(db, user, content="Template", social_connection_id=threads.id,
                     per_connection_settings={str(bsky.id): {TARGET_KEY: True}})
    _row, secret = api_keys.create_key(db, user, name="ci", scopes=[SCOPE_READ, SCOPE_DRAFTS])
    db.commit()
    headers = {"Authorization": f"Bearer {secret}"}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        made = await client.post("/api/v1/sets", headers=headers, json={"post_id": str(post.id), "name": "Duo"})
        assert made.status_code == 201, made.text
        set_id = made.json()["set"]["id"]
        taken = await client.post("/api/v1/sets", headers=headers, json={"post_id": str(post.id), "name": "duo"})
        assert (taken.status_code, taken.json()["code"]) == (409, "set_name_taken")
        fields = await client.patch("/api/v1/sets/duo", headers=headers, json={"first_comment": "Link"})
        assert fields.status_code == 200 and fields.json()["set"]["first_comment"] == "Link"
        own = await client.post("/api/v1/sets", headers=headers, json={"name": "Own", "connection_ids": [str(x.id)]})
        assert own.status_code == 201 and own.json()["created"] is True
        assert (await client.delete("/api/v1/sets/own", headers=headers)).status_code == 200
        renamed = await client.patch("/api/v1/sets/duo", headers=headers, json={"name": "Pair"})
        assert renamed.json()["set"]["name"] == "Pair"

        drafted = await client.post("/api/v1/drafts", headers=headers, json={"set": "Pair"})
        assert drafted.status_code == 201, drafted.text
        assert drafted.json()["draft"]["connection_id"] == str(threads.id)
        posted = await client.post("/api/v1/posts", headers=headers, json={"set": set_id})
        assert posted.status_code == 201, posted.text
        assert posted.json()["connection_ids"] == [str(threads.id), str(bsky.id)]
        no_text = await client.post("/api/v1/posts", headers=headers, json={})
        assert no_text.status_code == 422

        assert (await client.get("/api/v1/sets", headers=headers)).json()["count"] == 1
        deleted = await client.delete(f"/api/v1/sets/{set_id}", headers=headers)
        assert deleted.status_code == 200 and deleted.json()["deleted"] is True


def test_web_routes_save_list_and_start_a_draft(db, three, client, monkeypatch):
    from tests.factories.users import auth_headers

    user, x, threads, bsky = three
    post = make_post(db, user, content="Web template", social_connection_id=bsky.id, first_comment="c1")
    db.commit()
    mine = auth_headers(user)
    made = client.post("/api/sets", headers=mine, json={"post_id": str(post.id), "name": "Web"})
    assert made.status_code == 201, made.text
    set_id = made.json()["id"]
    assert [s["name"] for s in client.get("/api/sets", headers=mine).json()["sets"]] == ["Web"]
    fired = []
    monkeypatch.setattr("app.services.posts.created_event.analytics_capture", lambda **kw: fired.append(kw))
    drafted = client.post(f"/api/sets/{set_id}/draft", headers=mine)
    assert drafted.status_code == 201, drafted.text
    new = drafted.json()["post"]
    assert new["id"] != str(post.id) and new["content"] == "Web template"
    assert drafted.json()["dropped_accounts"] == []
    assert [(e["event"], e["properties"]["source"]) for e in fired] == [("post_created", "set")]
    other = make_user(db)
    db.commit()
    assert client.post(f"/api/sets/{set_id}/draft", headers=auth_headers(other)).status_code == 404
    assert client.get("/api/sets", headers=auth_headers(other)).json()["sets"] == []
    assert client.delete(f"/api/sets/{set_id}", headers=mine).status_code == 204


async def test_a_chat_posts_staged_copy_takes_the_sets_settings(db, three):
    """A live chat turn lost them: they were laid on before the post reached the board."""
    from app.agents.graph.agent_v2.set_adapters import apply_setup, setup_lines

    user, x, threads, bsky = three
    post = {"id": "p1", "text": "Hello", "social_connection_id": str(threads.id), "platform": "threads",
            "per_connection_settings": {str(x.id): {"target": True}}}
    state = {"_user_id": str(user.id), "posts": [], "_pending_post:p1": post,
             "connected_accounts": [{"id": str(c.id), "platform": c.platform, "username": c.platform_username}
                                    for c in three[1:]]}
    from_set = {"set_id": "s", "set_name": "Launch", "first_comment": "hi", "labels": ["News"],
                "network_settings": {str(x.id): {"reply_settings": "following"},
                                     str(bsky.id): {"reply_settings": "following"}}}
    assert await apply_setup(state, from_set, ["p1"]) == []
    kept = state["_pending_post:p1"]["per_connection_settings"]
    assert kept[str(x.id)]["reply_settings"] == "following" and kept[str(x.id)]["target"] is True
    assert str(bsky.id) not in kept and state["posts"] == []

    said = setup_lines(from_set, [])
    assert "first comment and tags" in said and "Launch" in said
    assert setup_lines({"set_name": "Launch"}, []) == ""
    assert "could not be put" in setup_lines({"set_name": "Launch"}, ["save_refused"])


PLUG = {"plug_min_likes": 20, "plug_window_minutes": 1440, "plug_reply": "Thanks", "plug_repost": False}


async def test_what_is_left_of_a_sets_accounts_decides_its_comment_plug_and_thread(db, monkeypatch, three, client):
    """X gone, LinkedIn left: the draft is made, without what LinkedIn cannot take."""
    from app.mcp.tools_drafts import create_draft
    from tests.factories.users import auth_headers

    user, x, *_ = three
    linkedin = make_connection(db, user, platform="linkedin", platform_user_id="9", platform_username="Me")
    row = _set_row(db, user, "Duo", [(x, {}), (linkedin, {})], parts=["One", "Two"], first_comment="c1", plug=PLUG)
    as_caller(monkeypatch, db, user)
    db.delete(x)
    db.commit()
    body = await create_draft(set="Duo")
    assert body["skipped"] == ["first_comment", "auto_plug", "thread"]
    post = db.get(Post, UUID(body["draft"]["id"]))
    assert (post.content, post.first_comment, post.plug_min_likes) == ("One\n\nTwo", None, None)
    web = client.post(f"/api/sets/{row.id}/draft", headers=auth_headers(user))
    assert web.status_code == 201, web.text
    assert sorted(web.json()["skipped"]) == ["auto_plug", "first_comment", "thread"]
    assert web.json()["post"]["content"] == "One\n\nTwo"


async def test_a_paused_channel_is_dropped_like_a_disconnected_one(db, monkeypatch, three):
    from app.mcp.tools_drafts import create_draft
    from app.services import plan_limits

    user, x, threads, _ = three
    _set_row(db, user, "Duo", [(x, {}), (threads, {})], parts=["Hi"])
    as_caller(monkeypatch, db, user)
    monkeypatch.setattr(plan_limits, "paused_connection_ids", lambda *_a: {x.id})
    body = await create_draft(set="Duo")
    assert body["draft"]["connection_id"] == str(threads.id)
    assert [d["connection_id"] for d in body["dropped_accounts"]] == [str(x.id)]


async def test_a_denied_grant_gets_no_plug(db, monkeypatch, three):
    from app.mcp.tools_drafts import create_draft
    from app.services.publish import mcp_authorization

    user, x, *_ = three
    _set_row(db, user, "Plugged", [(x, {})], parts=["Hi"], plug=PLUG)
    as_caller(monkeypatch, db, user)
    monkeypatch.setattr(mcp_authorization, "hold_grant", lambda *_a, **_k: "denied")
    body = await create_draft(set="Plugged")
    assert body["skipped"] == ["auto_plug"]
    assert db.get(Post, UUID(body["draft"]["id"])).plug_min_likes is None


async def test_an_unfinished_post_never_continues_on_another_account(db, three):
    """Preview for Threads, Threads disconnected, confirm: never the default X account."""
    from app.api.routes.v1 import posts as v1_posts

    _user, x, threads, _ = three
    draft = {"status": "draft", "updated_at": "t", "parts": [{"text": "Hi"}], "connection_id": str(threads.id)}
    record = {"state": v1_posts._state(draft)}
    assert v1_posts._untouched(draft, record)
    assert not v1_posts._untouched({**draft, "connection_id": None}, record)
    assert not v1_posts._untouched({**draft, "connection_id": str(x.id)}, record)


async def test_the_chat_agent_knows_the_sets_by_name(db, three):
    """QA: "with my LinkedIn first set", unquoted, was read as a LinkedIn post."""
    from app.agents.graph.agent_v2.set_adapters import SETS_KEY, read_sets_index, sets_block

    user, x, threads, _ = three
    state = {"_user_id": str(user.id)}
    assert await read_sets_index(state) == [] and sets_block({SETS_KEY: []}) == ""
    _set_row(db, user, "LinkedIn first", [(threads, {}), (x, {})])
    state[SETS_KEY] = await read_sets_index(state)
    assert "LinkedIn first" in sets_block(state) and "@me_t" in sets_block(state)


def test_every_action_the_chat_agent_is_offered_passes_the_batch_check():
    """QA: the agent sent `set`, offered in the schema, and the check answered it cannot be done in this chat."""
    from app.agents.graph.agent_v2.actions import batch_schema
    from app.agents.graph.agent_v2.validate import SUPPORTED_KINDS

    offered = {o["properties"]["kind"]["enum"][0] for o in batch_schema()["items"]["anyOf"]}
    assert offered == set(SUPPORTED_KINDS)


async def test_the_chat_saves_renames_and_deletes_a_set(db, monkeypatch, three):
    """QA: none of the three ran in a live chat; a post never saved is saved to the drafts first."""
    from types import SimpleNamespace

    from app.agents.graph.agent_v2 import calendar_adapters
    from app.agents.graph.agent_v2.actions import SetAction
    from app.agents.graph.agent_v2.adapters import ActionResult
    from app.agents.graph.agent_v2.set_adapters import run_set
    from app.agents.graph.agent_v2.user_settings_adapters import read_sets

    user, x, *_ = three
    draft = make_post(db, user, content="Hi", social_connection_id=x.id)
    db.commit()
    board = {"id": "p1", "text": "Hi", "social_connection_id": str(x.id)}
    state = {"_user_id": str(user.id), "posts": [board]}

    async def save_draft(_ctx, action, _made):
        assert (action.op, action.targets) == ("save_draft", ["1"])
        board["saved_draft_id"] = str(draft.id)
        yield ActionResult(ok=True, noop=True, text="Saved to drafts!")

    monkeypatch.setattr(calendar_adapters, "run_manage", save_draft)

    async def run(**fields):
        return [r async for r in run_set(SimpleNamespace(state=state), SetAction(kind="set", **fields), {})][-1]

    saved = await run(op="save", target="1", name="Friday ship")
    assert saved.ok and "Friday ship" in saved.text and "in your drafts now too" in saved.text
    again = await run(op="save", target="1", name="Friday ship")
    assert (again.ok, again.code) == (False, "set_name_taken")
    assert (await run(op="save", target="1", name="Friday ship", replace=True)).ok
    assert [s["name"] for s in (await read_sets(state))["sets"]] == ["Friday ship"]
    assert (await run(op="save", set="Friday ship", name="Weekly")).ok
    assert (await run(op="delete", set="Weekly")).ok
    assert (await read_sets(state))["sets"] == "none"


async def test_a_set_is_made_and_changed_from_its_fields_with_no_post(db, monkeypatch, three):
    """12-16: an AI app and the chat could only overwrite a Set from a post, losing what the post did not hold."""
    from app.mcp.tools_sets import save_set

    user, x, threads, bsky = three
    as_caller(monkeypatch, db, user)
    made = await save_set(name="Launch", connection_ids=[str(threads.id), str(x.id)],
                          network_settings={str(x.id): {"reply_settings": "following"}})
    assert made["created"] and [a["connection_id"] for a in made["set"]["accounts"]] == [str(threads.id), str(x.id)]
    assert made["set"]["accounts"][1]["network_settings"] == {"reply_settings": "following"}
    assert "parts" not in made["set"]

    row = db.query(PostSet).one()
    row.content = {**row.content, "plug": PLUG}
    db.commit()
    full = await save_set(set="launch", first_comment="Link", labels=["news"], parts=["Hi"])
    added = await save_set(set="Launch", connection_ids=[str(threads.id), str(x.id), str(bsky.id)])
    for body in (full, added):  # what the call does not name stays
        assert body["created"] is False and body["set"]["id"] == made["set"]["id"]
        assert (body["set"]["first_comment"], body["set"]["labels"], body["set"]["parts"]) == ("Link", ["news"], ["Hi"])
        assert body["set"]["plug"]["plug_reply"] == "Thanks"
    assert len(added["set"]["accounts"]) == 3
    assert added["set"]["accounts"][1]["network_settings"] == {"reply_settings": "following"}

    cleared = (await save_set(set="Launch", name="Launch 2", first_comment="", labels=[], parts=[],
                              network_settings={str(x.id): {"reply_settings": None}}))["set"]
    assert cleared["name"] == "Launch 2" and not {"first_comment", "labels", "parts"} & set(cleared)
    assert "network_settings" not in cleared["accounts"][1]
    assert db.query(Post).count() == 0  # no post is left behind


async def test_a_wrong_change_leaves_the_set_as_it_was(db, monkeypatch, three):
    from app.mcp.tools_sets import save_set

    user, x, threads, _ = three
    stranger = make_x_connection(db, make_user(db), platform_user_id="77", platform_username="other")
    _set_row(db, user, "Duo", [(x, {}), (threads, {})], parts=["Hi"])
    as_caller(monkeypatch, db, user)
    for fields, code in (
        ({"connection_ids": [str(x.id), str(stranger.id)]}, "not_found"),
        ({"connection_ids": []}, "invalid_argument"),
        ({"network_settings": {str(x.id): {"reply_settings": "nonsense"}}}, "network_settings_invalid"),
        ({"network_settings": {str(x.id): {"board_id": "1"}}}, "invalid_argument"),
        ({"post_id": str(uuid.uuid4()), "parts": ["a"]}, "invalid_argument"),
        ({}, "invalid_argument"),
    ):
        with pytest.raises(ToolError) as refused:
            await save_set(set="Duo", **fields)
        assert _error(refused)["code"] == code, fields
    with pytest.raises(ToolError) as no_accounts:
        await save_set(name="Nothing")
    assert _error(no_accounts)["code"] == "invalid_argument"
    with pytest.raises(ToolError) as taken:
        await save_set(name="duo", connection_ids=[str(x.id)])
    assert _error(taken)["code"] == "set_name_taken"
    content = db.query(PostSet).one().content
    assert len(content["accounts"]) == 2 and content["parts"] == ["Hi"]


async def test_a_disconnected_account_and_what_is_left_off_stay_in_a_changed_set(db, monkeypatch, three):
    """X gone, LinkedIn left, which takes no thread and no comment: adding a tag keeps all three."""
    from app.mcp.tools_sets import save_set

    user, x, *_ = three
    linkedin = make_connection(db, user, platform="linkedin", platform_user_id="9", platform_username="Me")
    _set_row(db, user, "Duo", [(x, {"reply_settings": "following"}), (linkedin, {})], parts=["One", "Two"],
             first_comment="c1")
    gone = str(x.id)
    as_caller(monkeypatch, db, user)
    db.delete(x)
    db.commit()
    kept = (await save_set(set="Duo", labels=["news"]))["set"]
    assert [a.get("connected", True) for a in kept["accounts"]] == [False, True]
    assert kept["accounts"][0]["network_settings"] == {"reply_settings": "following"}
    assert (kept["parts"], kept["first_comment"], kept["labels"]) == (["One", "Two"], "c1", ["news"])
    left = (await save_set(set="Duo", connection_ids=[str(linkedin.id)]))["set"]
    assert gone not in [a["connection_id"] for a in left["accounts"]] and len(left["accounts"]) == 1


async def test_the_chat_makes_and_changes_a_set_without_a_post(db, three):
    """12-16, live: "add Facebook to my set" was refused, or took an account off the user's own post to do it."""
    from types import SimpleNamespace

    from app.agents.graph.agent_v2.actions import SetAction
    from app.agents.graph.agent_v2.set_adapters import run_set
    from app.agents.graph.agent_v2.user_settings_adapters import read_sets
    from app.agents.graph.agent_v2.validate import check_set

    user, x, threads, bsky = three
    state = {"_user_id": str(user.id), "posts": [],
             "connected_accounts": [{"id": str(c.id), "platform": c.platform, "username": c.platform_username}
                                    for c in three[1:]]}

    async def run(**fields):
        action = SetAction(kind="set", op="save", **fields)
        assert check_set(state, 1, action, [action]) == []
        return [r async for r in run_set(SimpleNamespace(state=state), action, {})][-1]

    replies = {"key": "reply_settings", "value": '"following"', "network": "x"}
    made = await run(name="Morning", accounts=[str(threads.id), str(x.id)], settings=[replies])
    assert made.ok and "Saved the set" in made.text
    assert (await run(set="morning", first_comment="Link", labels=["news"])).ok
    assert (await run(set="Morning", accounts=[str(bsky.id)], accounts_mode="add")).ok
    changed = await run(set="Morning", accounts=[str(threads.id)], accounts_mode="remove")
    assert "Updated the set" in changed.text and "first comment and tags" in changed.text
    one = (await read_sets(state))["sets"][0]
    assert [a["id"] for a in one["accounts"]] == [str(x.id), str(bsky.id)]
    assert one["accounts"][0]["settings"] == {"reply_settings": "following"}
    assert (one["first_comment"], one["labels"]) == ("Link", ["news"])
    assert (await run(set="Morning", first_comment_delay_seconds=120)).ok  # QA: the chat could not change the wait
    assert (await read_sets(state))["sets"][0]["first_comment_delay_seconds"] == 120
    nothing = await run(set="Morning", settings=[{"key": "board_id", "value": '"1"', "network": "pinterest"}])
    assert (nothing.ok, nothing.code) == (False, "not_found")

    both = SetAction(kind="set", op="save", target="1", name="N", labels=["a"])
    assert "set_post_alone" in [e["code"] for e in check_set({**state, "posts": [{"id": "p1"}]}, 1, both, [both])]
    bare = SetAction(kind="set", op="save", name="N")
    assert [e["code"] for e in check_set(state, 1, bare, [bare])] == ["needs_set"]


def test_every_operation_the_chat_runs_is_registered():
    import re
    from importlib import import_module
    from pathlib import Path

    from app.agents.tools import account_data
    from app.mcp.registry import TOOL_MANIFEST

    for module in account_data._TOOL_MODULES:
        import_module(module)
    agents = Path(account_data.__file__).parents[1]
    used = {name for f in agents.rglob("*.py") for name in re.findall(r'run_op\(\s*"([a-z_]+)"', f.read_text())}
    listed = " ".join(account_data._TOOL_MODULES)
    assert used and not [n for n in used if n not in TOOL_MANIFEST or TOOL_MANIFEST[n].body.__module__ not in listed]


async def test_a_confirm_is_refused_once_the_previewed_account_is_gone(monkeypatch):
    """Previewed on one account, disconnected, confirmed: never a new draft sent on another."""
    import json
    from types import SimpleNamespace

    from app.api.routes.v1 import posts as v1_posts
    from app.mcp.errors import McpFailure

    draft = {"status": "draft", "updated_at": "t", "parts": [{"text": "Hi"}], "connection_id": "a"}
    record = json.dumps({"post_id": str(UUID(int=1)), "state": v1_posts._state(draft)})
    monkeypatch.setattr(v1_posts, "_redis", lambda: SimpleNamespace(get=lambda _slot: record))
    now = {**draft}
    monkeypatch.setattr(v1_posts.drafts_ops, "get_one", lambda *_a: {"draft": now})
    assert (await v1_posts._unfinished_draft(None, "s", confirming=True))["draft"] is now
    now["connection_id"] = None
    assert await v1_posts._unfinished_draft(None, "s") is None
    with pytest.raises(McpFailure) as refused:
        await v1_posts._unfinished_draft(None, "s", confirming=True)
    assert refused.value.code == "account_gone"
