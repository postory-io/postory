"""A post's two no-login links on MCP and ``/api/v1``:
the app's "Share preview" and "Request approval" through the
web's own services (``post_share_links``, ``post_review``).

* ``create_preview_link`` makes the post's one live ``/p/`` link and answers it
  again; ``revoke_preview_link`` turns it off, and again is a success that
  revoked nothing; ``get_draft`` reads ``preview_url`` while it is live;
* ``request_review`` is safe to retry: a live, unexpired link on an unchanged
  draft is answered again (the client's approval kept); an edited draft gets
  a new link and the old one stops opening (``replaced_live_link``); an
  expired one is replaced without that flag; ``revoke_review_link`` keeps the
  comments, and again revoked nothing;
* ``get_draft`` shows ``client_review`` with ``expires_at`` and the newest 20
  comments plus ``comments_total`` — never the review URL;
* refusals: an archived post (``restore_then_review``), a sent one
  (``duplicate_then_review``), no account (``review_no_accounts``), another
  user's or a hidden post (``not_found``), a read-only grant (``scope_required``);
* the four ``/api/v1`` routes run the same operations, refusals in REST words.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastmcp.exceptions import ToolError

from app.models.post import Post
from app.models.post_review import PostReviewComment, PostReviewRequest
from app.services import api_keys
from app.services import post_review as reviews
from app.services import post_share_links as share
from tests.factories import make_post, make_scheduled_post, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db


def _error(raised) -> dict:
    return json.loads(str(raised.value))


def _token(url: str, kind: str) -> str:
    return url.rsplit(f"/{kind}/", 1)[1]


@pytest.fixture()
def owner(db, monkeypatch, fake_redis):  # noqa: F811
    user = make_user(db)
    x = make_x_connection(db, user, platform_user_id="1", platform_username="acme_x")
    post = make_post(db, user, content="Launch day copy", social_connection_id=x.id)
    db.commit()
    as_caller(monkeypatch, db, user)
    return user, x, post


async def test_preview_link_is_made_once_answered_again_and_revoked(db, owner):
    from app.mcp.tools_drafts import get_draft
    from app.mcp.tools_review_links import create_preview_link, revoke_preview_link

    _user, _x, post = owner
    made = await create_preview_link(post_id=str(post.id))
    assert made["already_existed"] is False and "/p/" in made["preview_url"]
    again = await create_preview_link(post_id=str(post.id))
    assert (again["preview_url"], again["already_existed"]) == (made["preview_url"], True)
    assert (await get_draft(post_id=str(post.id)))["draft"]["preview_url"] == made["preview_url"]

    revoked = await revoke_preview_link(post_id=str(post.id))
    assert revoked["revoked"] is True
    db.expire_all()
    assert share.resolve(db, _token(made["preview_url"], "p")) is None
    assert "preview_url" not in (await get_draft(post_id=str(post.id)))["draft"]
    assert (await revoke_preview_link(post_id=str(post.id)))["revoked"] is False


async def test_request_review_is_safe_to_retry_and_new_once_the_draft_changes(db, owner):
    from app.mcp.tools_drafts import get_draft, update_draft
    from app.mcp.tools_review_links import request_review

    _user, x, post = owner
    first = await request_review(post_id=str(post.id))
    assert (first["status"], first["already_existed"]) == ("waiting", False)
    assert first["expires_at"] and "replaced_live_link" not in first
    token = _token(first["url"], "r")

    reviews.add_comment(db, token, body="Love it", author_name="Dana", account_key="a1")
    reviews.decide(db, token, "approve")

    retry = await request_review(post_id=str(post.id))
    assert (retry["url"], retry["status"], retry["already_existed"]) == (first["url"], "approved", True)

    read = await get_draft(post_id=str(post.id))
    review = read["draft"]["client_review"]
    assert (review["status"], review["changed_since"], review["comments_total"]) == ("approved", False, 1)
    [comment] = review["comments"]
    assert (comment["author_name"], comment["text"]) == ("Dana", "Love it")
    assert comment["account"] == {"platform": "x", "handle": "acme_x"}
    assert review["expires_at"]
    assert "/r/" not in json.dumps(read)  # the URL approves: only request_review answers it

    await update_draft(post_id=str(post.id), parts=[{"text": "Launch day copy, edited"}])
    fresh = await request_review(post_id=str(post.id))
    assert fresh["url"] != first["url"]
    assert (fresh["status"], fresh["already_existed"], fresh["replaced_live_link"]) == ("waiting", False, True)
    db.expire_all()
    assert reviews.resolve_public(db, token) is None
    # The old request, its decision and comment stay.
    assert db.query(PostReviewComment).count() == 1


async def test_an_expired_link_is_replaced_without_saying_it_replaced_a_live_one(db, owner):
    from app.mcp.tools_review_links import request_review

    _user, _x, post = owner
    first = await request_review(post_id=str(post.id))
    db.expire_all()
    row = db.query(PostReviewRequest).one()
    row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()

    fresh = await request_review(post_id=str(post.id))
    assert fresh["url"] != first["url"] and fresh["already_existed"] is False
    assert "replaced_live_link" not in fresh


async def test_revoking_the_review_link_keeps_the_comments(db, owner):
    from app.mcp.tools_drafts import get_draft
    from app.mcp.tools_review_links import request_review, revoke_review_link

    _user, _x, post = owner
    first = await request_review(post_id=str(post.id))
    token = _token(first["url"], "r")
    reviews.add_comment(db, token, body="Change the hook")

    assert (await revoke_review_link(post_id=str(post.id)))["revoked"] is True
    db.expire_all()
    assert reviews.resolve_public(db, token) is None
    review = (await get_draft(post_id=str(post.id)))["draft"]["client_review"]
    assert (review["status"], review["comments_total"]) == ("revoked", 1)
    assert "account" not in review["comments"][0]  # on the whole post
    assert (await revoke_review_link(post_id=str(post.id)))["revoked"] is False


async def test_get_draft_shows_the_newest_twenty_comments_and_the_total(db, owner):
    from app.mcp.tools_drafts import get_draft
    from app.mcp.tools_review_links import request_review

    _user, _x, post = owner
    first = await request_review(post_id=str(post.id))
    request = db.query(PostReviewRequest).one()
    base = datetime.now(timezone.utc)
    for i in range(25):
        db.add(PostReviewComment(request_id=request.id, body=f"c{i}", created_at=base + timedelta(seconds=i)))
    db.commit()

    review = (await get_draft(post_id=str(post.id)))["draft"]["client_review"]
    assert review["comments_total"] == 25
    assert [c["text"] for c in review["comments"]] == [f"c{i}" for i in range(24, 4, -1)]
    assert first["url"] not in json.dumps(review)


async def test_refusals_name_the_step_that_makes_a_reviewable_draft(db, monkeypatch, fake_redis):  # noqa: F811
    from app.mcp.tools_review_links import create_preview_link, request_review, revoke_review_link

    user = make_user(db)
    x = make_x_connection(db, user, platform_user_id="1", platform_username="acme_x")
    archived = make_post(db, user, content="Put away", status="archived", social_connection_id=x.id)
    sent = make_post(db, user, content="Went out", status="archived", social_connection_id=x.id)
    make_scheduled_post(db, user, sent, x, status="published", platform_post_id="99",
                        published_at=datetime.now(timezone.utc))
    no_account = make_post(db, user, content="Nobody yet")
    hidden = make_post(db, user, content="Studio", status="session_shadow", social_connection_id=x.id)
    other = make_post(db, make_user(db), content="Not yours")
    db.commit()
    as_caller(monkeypatch, db, user)

    with pytest.raises(ToolError) as restore:
        await request_review(post_id=str(archived.id))
    body = _error(restore)
    assert (body["code"], body["hint_id"], body["post_status"]) == ("review_not_a_draft", "restore_then_review", "archived")

    with pytest.raises(ToolError) as copy:
        await request_review(post_id=str(sent.id))
    assert (_error(copy)["code"], _error(copy)["hint_id"]) == ("review_not_a_draft", "duplicate_then_review")

    with pytest.raises(ToolError) as accounts:
        await request_review(post_id=str(no_account.id))
    assert (_error(accounts)["code"], _error(accounts)["hint_id"]) == ("review_no_accounts", "accounts_then_review")

    for post in (hidden, other):
        for tool in (create_preview_link, request_review, revoke_review_link):
            with pytest.raises(ToolError) as missing:
                await tool(post_id=str(post.id))
            assert _error(missing)["code"] == "not_found", (tool.__name__, post.status)
    db.expire_all()
    assert db.query(PostReviewRequest).count() == 0


async def test_a_read_only_grant_makes_and_revokes_nothing(db, monkeypatch, fake_redis):  # noqa: F811
    from app.mcp.registry import SCOPE_READ
    from app.mcp.tools_review_links import (
        create_preview_link, request_review, revoke_preview_link, revoke_review_link,
    )

    user = make_user(db)
    x = make_x_connection(db, user, platform_user_id="1", platform_username="acme_x")
    post = make_post(db, user, content="Copy", social_connection_id=x.id)
    db.commit()
    as_caller(monkeypatch, db, user, scopes=[SCOPE_READ])

    for tool in (create_preview_link, revoke_preview_link, request_review, revoke_review_link):
        with pytest.raises(ToolError) as refused:
            await tool(post_id=str(post.id))
        assert _error(refused)["code"] == "scope_required", tool.__name__
    db.expire_all()
    assert db.query(PostReviewRequest).count() == 0 and share.live_link(db, post.id) is None


# --------------------------------------------------------------------------- #
# /api/v1
# --------------------------------------------------------------------------- #
def _key(db, user, *, read_only: bool = False) -> dict:
    from app.models.mcp_oauth import McpOAuthGrant

    row, secret = api_keys.create_key(db, user, name="ci", scopes=[])
    if read_only:  # a key's drafts row is always on: a grant from before it was
        db.query(McpOAuthGrant).filter(McpOAuthGrant.id == row["grant_id"]).update(
            {McpOAuthGrant.scopes: ["postory:read"]}, synchronize_session=False,
        )
    db.commit()
    return {"Authorization": f"Bearer {secret}"}


def _client():
    from app.main import app

    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_rest_runs_the_same_operations(db, fake_redis):  # noqa: F811
    user = make_user(db)
    x = make_x_connection(db, user, platform_user_id="1", platform_username="acme_x")
    post = make_post(db, user, content="Copy", social_connection_id=x.id)
    archived = make_post(db, user, content="Put away", status="archived", social_connection_id=x.id)
    db.commit()
    headers, read_only = _key(db, user), _key(db, user, read_only=True)
    base = f"/api/v1/drafts/{post.id}"

    async with _client() as client:
        made = await client.post(f"{base}/preview-link", headers=headers)
        assert made.status_code == 200, made.text
        assert made.json()["already_existed"] is False
        again = await client.post(f"{base}/preview-link", headers=headers)
        assert (again.json()["preview_url"], again.json()["already_existed"]) == (made.json()["preview_url"], True)

        review = await client.post(f"{base}/review-request", headers=headers)
        assert review.status_code == 200, review.text
        retry = await client.post(f"{base}/review-request", headers=headers)
        assert (retry.json()["url"], retry.json()["already_existed"]) == (review.json()["url"], True)

        read = await client.get(base, headers=read_only)
        assert read.status_code == 200, read.text
        assert read.json()["draft"]["preview_url"] == made.json()["preview_url"]
        assert read.json()["draft"]["client_review"]["status"] == "waiting"
        assert review.json()["url"] not in read.text

        denied = await client.post(f"{base}/review-request", headers=read_only)
        assert (denied.status_code, denied.json().get("code")) == (403, "scope_required"), denied.text

        refused = await client.post(f"/api/v1/drafts/{archived.id}/review-request", headers=headers)
        assert (refused.status_code, refused.json()["code"]) == (409, "review_not_a_draft")
        assert f"POST /api/v1/drafts/{archived.id}/restore" in refused.json()["hint"]

        for path in ("preview-link", "review-request"):
            gone = await client.delete(f"{base}/{path}", headers=headers)
            assert (gone.status_code, gone.json()["revoked"]) == (200, True), path
            none = await client.delete(f"{base}/{path}", headers=headers)
            assert (none.status_code, none.json()["revoked"]) == (200, False), path
    db.expire_all()
    assert db.get(Post, post.id).status == "draft"


async def test_a_write_echo_answers_the_live_preview_link_and_never_makes_one(db, owner):
    """update_draft (and PATCH /drafts) answered preview_url null for a
    post with a live link. Every single-draft echo reads it as get_draft does; none makes one."""
    from app.mcp.tools_drafts import get_draft, update_draft
    from app.mcp.tools_removal import archive_draft
    from app.mcp.tools_restore import restore_draft
    from app.models.post_share_link import PostShareLink

    user, x, post = owner
    bare = make_post(db, user, content="No link", social_connection_id=x.id)
    db.commit()
    url = share.preview_url_for(post, db=db, create=True)

    edited = await update_draft(post_id=str(post.id), parts=[{"text": "Launch day copy, edited"}])
    assert edited["draft"]["preview_url"] == url == (await get_draft(post_id=str(post.id)))["draft"]["preview_url"]
    plain = await update_draft(post_id=str(bare.id), parts=[{"text": "Still no link"}])
    assert "preview_url" not in plain["draft"]
    # An archived post keeps its live link; restored, the echo answers it as get_draft does.
    await archive_draft(post_id=str(post.id))
    restored = await restore_draft(post_id=str(post.id))
    assert restored["draft"]["preview_url"] == url
    db.expire_all()
    assert db.query(PostShareLink).count() == 1  # read only: no echo made one


async def test_rest_patch_answers_the_live_preview_link(db, fake_redis):  # noqa: F811
    user = make_user(db)
    x = make_x_connection(db, user, platform_user_id="1", platform_username="acme_x")
    post = make_post(db, user, content="Copy", social_connection_id=x.id)
    db.commit()
    url = share.preview_url_for(post, db=db, create=True)
    headers = _key(db, user)

    async with _client() as client:
        patched = await client.patch(f"/api/v1/drafts/{post.id}", headers=headers,
                                     json={"parts": [{"text": "Copy, edited"}]})
    assert patched.status_code == 200, patched.text
    assert patched.json()["preview_url"] == url == patched.json()["draft"]["preview_url"]
