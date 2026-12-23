"""Security boundary: an MCP token can propose, but only normal login approves.

With ``users.mcp_require_browser_approval`` on. The default chat mode, and the
fail-closed refusal when the setting flips between preflight and spend, are
the last tests in this file.
"""
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlparse

import pytest
from fastmcp.exceptions import ToolError

from app.mcp import confirm_store
from app.models.mcp_oauth import McpOAuthGrant
from app.models.publish_task import PublishTask
from app.services import mcp_approvals
from tests.factories import auth_headers, make_post, make_user, make_threads_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.unit.mcp._publish_support import solo, dispatched, _error  # noqa: F401

pytestmark = pytest.mark.db


def _audit_modes(db, tool):
    """``approval_mode`` of each successful audit row for ``tool``."""
    from app.models.mcp_oauth import McpAuditEvent

    rows = db.query(McpAuditEvent).filter(
        McpAuditEvent.tool == tool, McpAuditEvent.status == "ok"
    ).all()
    return [(row.args_summary or {}).get("approval_mode") for row in rows]


async def proposal(db, solo):
    from app.mcp.tools_publish import preflight_publish

    user, conn, grant = solo
    # Browser approval is opt-in; every proposal in this file exercises it.
    user.mcp_require_browser_approval = True
    db.commit()
    post = make_post(db, user, content="Exactly this post", social_connection_id=conn.id)
    body = await preflight_publish(post_id=str(post.id))
    assert body["ok"], body
    assert body["approval_required"] is True and body["approval_status"] == "pending"
    proposal_id = parse_qs(urlparse(body["approval_url"]).query)["proposal"][0]
    assert body["confirmation_token"] not in body["approval_url"]
    return post, body, proposal_id


async def test_other_user_and_mcp_bearer_cannot_view_or_decide(db, client, solo, fake_redis):
    from tests.unit.mcp.test_mcp_auth import _mcp_token

    user, conn, grant_id = solo
    _, body, proposal_id = await proposal(db, solo)
    other = make_user(db, is_admin=True)
    grant = db.get(McpOAuthGrant, grant_id)
    # Follow the issuing API instead of fabricating a token middleware might reject for another reason.
    token = _mcp_token(user, grant, extra={"scp": " ".join(grant.scopes)})
    for headers, expected in [(auth_headers(other), 404), ({"Authorization": f"Bearer {token}"}, 401), ({}, 401)]:
        seen = client.get(f"/api/mcp/approvals/{proposal_id}", headers=headers)
        decided = client.post(f"/api/mcp/approvals/{proposal_id}/decision", headers=headers,
                              json={"allow": True})
        assert seen.status_code == expected
        assert decided.status_code == expected
        # Nothing about the proposal leaks past the owner check — the asking
        # app's name is resolved only after it, never in the refusal.
        assert "Probe client" not in seen.text and "Probe client" not in decided.text
    assert confirm_store.consume(body["confirmation_token"]) is None


async def test_denial_is_final_and_approval_does_not_extend_ttl(db, solo, fake_redis):
    user, _, _ = solo
    _, body, proposal_id = await proposal(db, solo)
    loaded = confirm_store.load_proposal(proposal_id)
    fake_redis.expire(loaded[0], 60)
    assert mcp_approvals.decide_approval(db, user, proposal_id, allow=False)["state"] == "denied"
    assert mcp_approvals.decide_approval(db, user, proposal_id, allow=True)["state"] == "denied"
    assert fake_redis.ttl(loaded[0]) <= 60
    assert confirm_store.consume(body["confirmation_token"]) is None


async def test_changed_content_and_revocation_refuse_approval(db, solo, fake_redis):
    user, _, grant = solo
    post, body, proposal_id = await proposal(db, solo)
    post.content = "Injected after preview"
    db.commit()
    assert mcp_approvals.decide_approval(db, user, proposal_id, allow=True)["state"] == "changed"
    assert confirm_store.consume(body["confirmation_token"]) is None
    db.get(McpOAuthGrant, grant).revoked_at = user.created_at
    db.commit()
    assert mcp_approvals.get_approval(db, user, proposal_id)["state"] == "revoked"


async def test_a_draft_edited_while_its_approval_waits_asks_for_a_new_preview(db, solo, fake_redis, dispatched):
    """The approval page offers no Allow for it any more, so the app is never told to keep waiting."""
    from app.mcp.tools_publish import publish_draft

    user, conn, _ = solo
    post, body, proposal_id = await proposal(db, solo)

    async def refusal(of=post):
        with pytest.raises(ToolError) as raised:
            await publish_draft(post_id=str(of.id), confirmation_token=body["confirmation_token"])
        return _error(raised)["code"]

    # Another post handed the same token hears nothing of the change.
    other = make_post(db, user, content="Another post", social_connection_id=conn.id)
    post.content = "Edited while it waits"
    db.commit()
    assert await refusal(other) == "approval_pending"
    assert await refusal() == "draft_changed"
    assert mcp_approvals.get_approval(db, user, proposal_id)["state"] == "changed"

    # The token was not spent: the draft as it was shown can still be approved, by the browser alone.
    post.content = "Exactly this post"
    db.commit()
    assert await refusal() == "approval_pending"
    assert not dispatched
    assert mcp_approvals.decide_approval(db, user, proposal_id, allow=True)["state"] == "approved"


async def test_another_apps_waiting_proposal_says_only_that_it_waits(db, solo, fake_redis, dispatched):
    from types import SimpleNamespace
    from uuid import uuid4

    from app.mcp import publish_ops
    from app.mcp.errors import McpFailure

    user, conn, _ = solo
    post, body, _ = await proposal(db, solo)
    post.content = "Edited while it waits"
    db.commit()
    stranger = SimpleNamespace(grant_id=uuid4(), created_via="mcp", in_app=False)
    with pytest.raises(McpFailure) as raised:
        publish_ops._refuse_if_pending(
            db, stranger, user, post, conn, token=body["confirmation_token"], kind="publish")
    assert raised.value.code == "approval_pending"


async def test_redis_approval_cas_and_consume_each_have_one_winner(db, solo, fake_redis):
    _, body, proposal_id = await proposal(db, solo)
    loaded = confirm_store.load_proposal(proposal_id)
    with ThreadPoolExecutor(max_workers=2) as pool:
        decisions = list(pool.map(lambda _: confirm_store.decide(loaded, allow=True), range(2)))
    assert sorted(decisions) == [False, True]
    with ThreadPoolExecutor(max_workers=2) as pool:
        spends = list(pool.map(lambda _: confirm_store.consume(body["confirmation_token"]), range(2)))
    assert sum(value is not None for value in spends) == 1


def test_legacy_unapproved_confirmation_fails_closed(fake_redis):
    import json
    fake_redis.set(confirm_store._key("old-token"), json.dumps({"user_id": "old"}))
    assert confirm_store.consume("old-token") is None


async def test_an_app_cannot_preview_an_off_platform_draft_or_read_its_delivery(db, solo, fake_redis, meta_preview):
    """X, Threads, Bluesky and LinkedIn are this surface's;
    an app cannot preview an Instagram draft or read its delivery.
    The draft is the user's own (``get_post`` is user-scoped), and its network
    is in preview and not open to them, so the preview says so —
    ``network_not_available`` (
    ``common._require_owner_network_open``): nothing foreign to hide. The
    delivery id stays hidden: ``not_found``."""
    from app.mcp.tools_publish import preflight_publish, get_publish_status
    from tests.factories import make_publish_task

    user, x, _ = solo
    instagram = make_threads_connection(db, user, platform="instagram")
    post = make_post(db, user, content="Private Instagram draft", social_connection_id=instagram.id)
    row = make_publish_task(db, user, connection=instagram, post=post, platform="instagram")
    with pytest.raises(ToolError) as result:
        await preflight_publish(post_id=str(post.id), connection_id=str(x.id))
    assert _error(result)["code"] == "network_not_available"
    with pytest.raises(ToolError) as result:
        await get_publish_status(task_id=str(row.id))
    assert _error(result)["code"] == "not_found"


async def test_invalid_publish_attempt_is_rate_charged_without_publish_quota(db, solo, fake_redis):
    from app.mcp.tools_publish import publish_draft
    from app.mcp.ratelimit import RateClass, peek

    user, _, _ = solo
    post, body, _ = await proposal(db, solo)
    writes_before = peek(user.id, RateClass.WRITE)["minute"]
    with pytest.raises(ToolError):
        await publish_draft(post_id=str(post.id), confirmation_token=body["confirmation_token"])
    assert peek(user.id, RateClass.WRITE)["minute"] == writes_before + 1
    assert peek(user.id, RateClass.PUBLISH).get("day") in (None, 0)


async def test_expired_or_unavailable_approval_never_publishes(db, solo, fake_redis, monkeypatch):
    from app.mcp.errors import Unavailable

    user, _, _ = solo
    _, body, proposal_id = await proposal(db, solo)
    loaded = confirm_store.load_proposal(proposal_id)
    fake_redis.delete(loaded[0])
    assert mcp_approvals.decide_approval(db, user, proposal_id, allow=True)["state"] == "expired"
    assert confirm_store.consume(body["confirmation_token"]) is None
    def offline():
        raise ConnectionError("test outage")
    monkeypatch.setattr(confirm_store, "_redis", offline)
    with pytest.raises(Unavailable):
        confirm_store.consume(body["confirmation_token"])


# --------------------------------------------------------------------------- #
# Chat approval (the default) and the mode switch
# --------------------------------------------------------------------------- #
async def test_default_chat_mode_has_no_approval_page_and_spends_once(
    db, solo, fake_redis, dispatched,
):
    from app.mcp.tools_publish import preflight_publish, publish_draft

    user, conn, _ = solo
    assert user.mcp_require_browser_approval is False
    post = make_post(db, user, content="Chat approved", social_connection_id=conn.id)
    body = await preflight_publish(post_id=str(post.id))
    assert body["ok"], body
    assert "approval_url" not in body
    assert body["approval_required"] is False
    assert body["approval_status"] == "needs_chat_yes"
    assert "approved_via" not in body
    assert body["expires_in"] == confirm_store.CONFIRM_TTL_SECONDS
    token = body["confirmation_token"]
    result = await publish_draft(post_id=str(post.id), confirmation_token=token)
    assert result["task_id"] == dispatched[0]
    assert result["approval_mode"] == "chat"
    assert _audit_modes(db, "publish_draft") == ["chat"]
    # While the first delivery is still pending, the in-flight guard refuses the
    # replay before the token is even looked at (`publish_guards`) — and nothing
    # new is dispatched.
    with pytest.raises(ToolError) as raised:
        await publish_draft(post_id=str(post.id), confirmation_token=token)
    assert _error(raised)["code"] == "already_publishing"
    assert len(dispatched) == 1
    # Once that delivery is settled, the spent token itself is what refuses.
    db.expire_all()
    row = db.query(PublishTask).one()
    row.status = "failed"
    db.commit()
    with pytest.raises(ToolError) as raised:
        await publish_draft(post_id=str(post.id), confirmation_token=token)
    assert _error(raised)["code"] == "confirmation_expired"
    assert len(dispatched) == 1


async def test_chat_token_is_refused_once_browser_approval_is_turned_on(
    db, solo, fake_redis, dispatched,
):
    from app.mcp.tools_publish import preflight_publish, publish_draft

    user, conn, _ = solo
    post = make_post(db, user, content="Approved in chat", social_connection_id=conn.id)
    body = await preflight_publish(post_id=str(post.id))
    assert body["approval_status"] == "needs_chat_yes"
    assert "approved_via" not in body
    user.mcp_require_browser_approval = True
    db.commit()
    with pytest.raises(ToolError) as raised:
        await publish_draft(post_id=str(post.id), confirmation_token=body["confirmation_token"])
    assert _error(raised)["code"] == "browser_approval_required"
    assert not dispatched


def test_approval_setting_route_toggles_and_is_listed(client, db, solo):
    user, _, _ = solo
    headers = auth_headers(user)
    assert client.get("/api/mcp/grants", headers=headers).json()["require_browser_approval"] is False
    response = client.patch("/api/mcp/grants/approval", headers=headers,
                            json={"require_browser_approval": True})
    assert response.status_code == 200, response.text
    assert response.json() == {"require_browser_approval": True}
    assert client.get("/api/mcp/grants", headers=headers).json()["require_browser_approval"] is True


async def test_a_decided_or_spent_proposal_still_opens(db, client, solo, fake_redis, dispatched):
    """Reopening the approval page after the decision answered 500.
    Redis Lua's cjson re-encodes an empty array as ``{}``, so a text-only
    post's ``media_ids: []`` came back as an object and the response model
    refused it. The state change must leave every other field as it was."""
    from app.mcp.tools_publish import publish_draft

    user, _conn, _grant = solo
    post, body, proposal_id = await proposal(db, solo)
    url = f"/api/mcp/approvals/{proposal_id}"
    # fakeredis' cjson keeps `[]`, real Redis' does not, so the guard here is
    # that the state change never goes through a Lua re-encode at all.
    evals: list = []
    real_eval = fake_redis.eval
    fake_redis.eval = lambda script, *a, **k: evals.append(script) or real_eval(script, *a, **k)
    assert client.post(f"{url}/decision", headers=auth_headers(user), json={"allow": True}).status_code == 200

    approved = client.get(url, headers=auth_headers(user))
    assert approved.status_code == 200, approved.text
    assert approved.json()["state"] == "approved"
    assert approved.json()["preview"]["parts"][0]["media_ids"] == []

    await publish_draft(post_id=str(post.id), confirmation_token=body["confirmation_token"])
    spent = client.get(url, headers=auth_headers(user))
    assert spent.status_code == 200, spent.text
    assert spent.json()["state"] == "consumed"
    assert spent.json()["preview"]["parts"][0]["media_ids"] == []
    assert not [script for script in evals if "cjson" in script]
