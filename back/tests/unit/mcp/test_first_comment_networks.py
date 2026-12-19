"""A first comment goes only to the accounts whose network takes one
(the registry's ``first_comment``; LinkedIn takes none). The
refusal is the registry's own (``posts.comment.comment_refusal_among`` →
422 ``capability_unsupported`` in the copy table's words), on every write that
sets the comment or its accounts and at schedule and publish. LinkedIn takes
no replies, no archive read and no thread either."""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastmcp.exceptions import ToolError

from app.mcp import networks
from app.mcp.draft_extras import check_first_comment, first_comment_note
from app.models.post import Post
from app.services.networks.capability_copy import capability_reason
from app.services.networks.registry import get_provider
from app.services.post_plan import COMMENT_OVERRIDE_KEY
from tests.factories import make_post, make_threads_connection, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db


def _copy(capability: str, platform: str = "linkedin") -> str:
    """The copy table's sentence for ``capability`` on ``platform``'s network."""
    provider = get_provider(platform)
    return capability_reason(capability, getattr(provider.capabilities, capability), provider.network_name)


def _acct(platform: str):
    return SimpleNamespace(id=uuid.uuid4(), platform=platform)


def _body(raised) -> dict:
    return json.loads(str(raised.value))


async def _answer(call) -> dict:
    """A tool's answer or its error body, whichever it gives."""
    try:
        return await call
    except ToolError as exc:
        return json.loads(str(exc))


@pytest.fixture()
def both(db, monkeypatch):
    user = make_user(db)
    x = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    linkedin = make_threads_connection(db, user, platform="linkedin", platform_user_id="li",
                                       platform_username="Kiln Studio")
    as_caller(monkeypatch, db, user)
    return user, x, linkedin


def _refused(body: dict, connection_id: str, capability: str = "first_comment") -> None:
    assert body["code"] == "capability_unsupported", body
    assert body["message"] == _copy(capability)
    assert (body["network"], body["capability"], body["connection_id"]) == ("linkedin", capability, connection_id)
    assert body["capability_state"] == getattr(get_provider("linkedin").capabilities, capability)


# --------------------------------------------------------------------------- #
# the rule itself
# --------------------------------------------------------------------------- #
def test_a_shared_comment_goes_to_the_networks_that_take_one():
    x, li = _acct("x"), _acct("linkedin")
    sends, skips = check_first_comment([x, li], "Link below")
    assert sends == [x] and skips == [li]
    assert first_comment_note(sends, skips) == "First comment goes to X only; LinkedIn takes no first comment."
    assert check_first_comment([x], "Link below") == ([x], [])
    assert first_comment_note([x], []) is None
    assert check_first_comment([li], None) == ([], []) and check_first_comment([li], "  ") == ([], [])


def test_no_account_that_takes_one_is_refused():
    li = _acct("linkedin")
    with pytest.raises(HTTPException) as refused:
        check_first_comment([li], "Link below")
    assert refused.value.status_code == 422 and refused.value.code == "capability_unsupported"
    assert refused.value.detail == _copy("first_comment") == "LinkedIn doesn't allow a first comment"
    assert refused.value.fields == {"network": "linkedin", "capability": "first_comment",
                                    "capability_state": "unsupported", "connection_id": str(li.id)}


def test_an_own_comment_on_an_account_that_takes_none_is_refused():
    x, li = _acct("x"), _acct("linkedin")
    with pytest.raises(HTTPException) as refused:
        check_first_comment([x, li], "Link below", {str(li.id): "Only for LinkedIn"})
    assert refused.value.code == "capability_unsupported" and refused.value.fields["connection_id"] == str(li.id)
    # "" is no comment on that account: nothing to refuse, X still sends the shared one.
    assert check_first_comment([x, li], "Link below", {str(li.id): ""}) == ([x], [])
    # An own comment where the network takes one is that account's.
    assert check_first_comment([x, li], None, {str(x.id): "Mine"}) == ([x], [])


# --------------------------------------------------------------------------- #
# create_draft, update_draft, schedule_draft
# --------------------------------------------------------------------------- #
async def test_create_x_and_linkedin_keeps_the_comment_and_says_where_it_goes(db, fake_redis, both):
    from app.mcp.tools_drafts import create_draft

    _user, x, linkedin = both
    made = await create_draft(parts=[{"text": "Launch"}], first_comment="Link: https://example.com",
                              connection_ids=[str(x.id), str(linkedin.id)])
    draft = made["draft"]
    assert draft["first_comment"] == "Link: https://example.com"
    assert draft["first_comment_note"] == "First comment goes to X only; LinkedIn takes no first comment."
    plain = await create_draft(parts=[{"text": "Launch"}], first_comment="Hi", connection_ids=[str(x.id)])
    assert "first_comment_note" not in plain["draft"]


async def test_create_linkedin_only_with_a_comment_is_refused_and_saves_nothing(db, fake_redis, both):
    from app.mcp.tools_drafts import create_draft

    user, x, linkedin = both
    before = db.query(Post).filter(Post.user_id == user.id).count()
    with pytest.raises(ToolError) as raised:
        await create_draft(parts=[{"text": "Launch"}], first_comment="Hi", connection_ids=[str(linkedin.id)])
    _refused(_body(raised), str(linkedin.id))
    # The batch is refused whole, naming the post.
    with pytest.raises(ToolError) as raised:
        await create_draft(posts=[{"parts": [{"text": "a"}], "connection_ids": [str(x.id)]},
                                  {"parts": [{"text": "b"}], "connection_ids": [str(linkedin.id)]}],
                           first_comment="Hi")
    assert _body(raised)["message"] == f"posts[1]: {_copy('first_comment')}"
    assert db.query(Post).filter(Post.user_id == user.id).count() == before


async def test_update_adding_linkedin_under_a_stored_comment_runs_the_rule(db, fake_redis, both):
    from app.mcp.tools_drafts import create_draft, update_draft

    _user, x, linkedin = both
    draft = (await create_draft(parts=[{"text": "Launch"}], first_comment="Hi",
                                connection_ids=[str(x.id)]))["draft"]
    added = (await update_draft(post_id=draft["id"], connection_ids=[str(x.id), str(linkedin.id)]))["draft"]
    assert added["first_comment_note"] == "First comment goes to X only; LinkedIn takes no first comment."
    # LinkedIn alone under that comment: refused, the draft unchanged.
    with pytest.raises(ToolError) as raised:
        await update_draft(post_id=draft["id"], connection_ids=[str(linkedin.id)])
    _refused(_body(raised), str(linkedin.id))
    db.expire_all()
    post = db.get(Post, uuid.UUID(draft["id"]))
    assert post.social_connection_id == x.id and post.first_comment == "Hi"
    # Clearing the comment while moving to LinkedIn is no refusal.
    moved = (await update_draft(post_id=draft["id"], connection_ids=[str(linkedin.id)], first_comment=""))
    assert moved["draft"]["platform"] == "linkedin" and "first_comment" not in moved["draft"]


async def test_schedule_refuses_a_comment_no_account_of_the_post_sends(db, fake_redis, both):
    """A draft saved for LinkedIn alone with a comment, or with LinkedIn's own
    one (written past the save check, as an older draft): the content gates
    refuse it at schedule and publish — the same rule, as an issue."""
    from app.mcp.tools_publish import preflight_publish, schedule_draft

    user, x, linkedin = both
    lone = make_post(db, user, content="Launch", social_connection_id=linkedin.id)
    lone.first_comment = "Hi"
    own = make_post(db, user, content="Launch", social_connection_id=x.id, per_connection_settings={
        str(linkedin.id): {"target": True, COMMENT_OVERRIDE_KEY: "Only LinkedIn"}})
    db.flush()
    for post in (lone, own):
        body = await _answer(schedule_draft(post_id=str(post.id), scheduled_at="next_slot",
                                            connection_id=str(linkedin.id)))
        assert body["code"] == "preflight_failed", body
        assert {"field": "first_comment", "code": "capability_unsupported",
                "message": _copy("first_comment")} in [
            {k: i[k] for k in ("field", "code", "message")} for i in body["issues"]]
        body = await _answer(preflight_publish(post_id=str(post.id), connection_id=str(linkedin.id)))
        assert body["ok"] is False and "capability_unsupported" in [i["code"] for i in body["issues"]]


# --------------------------------------------------------------------------- #
# the card, replies and threads
# --------------------------------------------------------------------------- #
def test_the_card_names_the_networks_that_send_the_comment():
    from app.mcp.widgets import payloads_post_cards as PPC

    pid, x, li = (str(uuid.uuid4()) for _ in range(3))
    conn = {x: {"platform": "x", "handle": "me"}, li: {"platform": "linkedin", "handle": "Kiln"}}
    post = {"status": "draft", "event_date": None, "text": "hi", "parts": 1, "first_comment": True,
            "accounts": [x, li], "versions": {}, "media": [], "deliveries": []}
    facts = {"tz": "UTC", "connections": conn, "posts": {pid: post}, "delivery_posts": {}}
    payload = PPC.post_cards_payload("create_draft", {"draft": {"id": pid}}, {}, uuid.uuid4(),
                                     load=lambda *_: facts)
    assert payload["posts"][0]["first_comment"] == ["x"]
    post["accounts"] = [li]
    payload = PPC.post_cards_payload("create_draft", {"draft": {"id": pid}}, {}, uuid.uuid4(),
                                     load=lambda *_: facts)
    assert "first_comment" not in payload["posts"][0]


async def test_answer_replies_refuses_a_linkedin_account(db, fake_redis, both):
    from app.mcp.tools_reply import answer_replies

    _user, _x, linkedin = both
    assert "linkedin" not in networks.reply_platforms()
    body = await _answer(answer_replies(connection_id=str(linkedin.id),
                                        items=[{"reply_to": "2001", "text": "thanks"}]))
    _refused(body, str(linkedin.id), "replies")
    assert body["message"] == "LinkedIn doesn't allow answering replies"


async def test_a_linkedin_thread_is_refused(db, fake_redis, both):
    """The registry gives LinkedIn no thread (``thread_mode`` none): a draft
    of several parts for LinkedIn alone is refused before anything is saved;
    beside X it saves and LinkedIn takes part 1 alone, no issue (was
    The block until its own one-part version)."""
    from app.mcp.tools_drafts import create_draft

    user, x, linkedin = both
    before = db.query(Post).filter(Post.user_id == user.id).count()
    with pytest.raises(ToolError) as raised:
        await create_draft(parts=[{"text": "one"}, {"text": "two"}], connection_ids=[str(linkedin.id)])
    assert _body(raised)["message"] == "LinkedIn does not support multipart posts"
    assert db.query(Post).filter(Post.user_id == user.id).count() == before
    pair = [str(x.id), str(linkedin.id)]
    draft = (await create_draft(parts=[{"text": "one"}, {"text": "two"}], connection_ids=pair))["draft"]
    issues = {a["platform"]: [i["code"] for i in a["issues"]] for a in draft["accounts"]}
    assert issues == {"x": [], "linkedin": []}
    assert {a["platform"]: len(a["parts"]) for a in draft["accounts"]} == {"x": 2, "linkedin": 1}
    own = (await create_draft(parts=[{"text": "one"}, {"text": "two"}], connection_ids=pair, versions=[
        {"connection_id": str(linkedin.id), "parts": [{"text": "one and two"}]}]))["draft"]
    assert all(not a["issues"] for a in own["accounts"])


async def test_rest_refuses_in_the_registry_and_route_words(fastapi_app, db, fake_redis, both):
    """REST names no MCP tool: a LinkedIn account on an archive route, or a
    LinkedIn-only draft with a comment, is the registry's 422 in the copy
    table's words; another off-scope account is a 409 in the route's words."""
    import httpx

    from app.mcp.scopes import SCOPE_DATA, SCOPE_DRAFTS
    from app.mcp.tools_content import list_posts
    from app.services import api_keys

    user, _x, linkedin = both
    # A network with no provider (each new network has one now; a preview one answers ``network_not_available``).
    instagram = make_threads_connection(db, user, platform="myspace", platform_user_id="ig")
    _row, key = api_keys.create_key(db, user, name="script", scopes=[SCOPE_DATA, SCOPE_DRAFTS])
    db.commit()
    headers = {"Authorization": f"Bearer {key}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(fastapi_app), base_url="http://test") as client:
        for path, params in (("/api/v1/archive/posts", {}), ("/api/v1/archive/replies", {}),
                             ("/api/v1/archive/search/posts", {"query": "tea"})):
            got = await client.get(path, headers=headers, params={"connection_id": str(linkedin.id), **params})
            assert got.status_code == 422, got.text
            _refused(got.json(), str(linkedin.id), "archive")
        made = await client.post("/api/v1/drafts", headers=headers, json={
            "parts": [{"text": "Launch"}], "connection_ids": [str(linkedin.id)], "first_comment": "Hi"})
        assert made.status_code == 422, made.text
        _refused(made.json(), str(linkedin.id))
        other = await client.post("/api/v1/drafts", headers=headers, json={
            "parts": [{"text": "Launch"}], "connection_ids": [str(instagram.id)]})
    assert other.status_code == 409, other.text
    assert other.json()["message"] == (
        f"This route works with {networks.names(networks.publish_platforms(), 'and')} accounts; "
        "this connection is a Myspace account.")
    mcp = await _answer(list_posts(connection_id=str(linkedin.id)))
    _refused(mcp, str(linkedin.id), "archive")
