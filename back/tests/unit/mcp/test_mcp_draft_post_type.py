"""``post_type`` on the draft tools and ``/api/v1/drafts``.

The kind of post (a reel, a story, a carousel…) goes to every account of the
draft whose network offers it — the primary too, in its
``per_connection_settings`` entry — and is skipped on the others; a kind no
account offers is refused with a coded ``invalid_argument``; ``""`` or
``null`` on an edit clears it back to what the media make it. Instagram and
Facebook are in preview: the user is an admin.
"""

from __future__ import annotations

import json
import uuid

import httpx
import pytest
from fastmcp.exceptions import ToolError

from app.mcp import networks
from app.mcp.scopes import SCOPE_PUBLISH
from app.models.post import Post
from app.services import api_keys
from app.services.networks.registry import PROVIDERS
from tests.factories import make_connection, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db


@pytest.fixture()
def accounts(db, monkeypatch):
    user = make_user(db, is_admin=True)
    ig = make_connection(db, user, platform="instagram", platform_username="me_ig")
    fb = make_connection(db, user, platform="facebook", platform_username="me_fb")
    x = make_x_connection(db, user, platform_username="me_x")
    as_caller(monkeypatch, db, user)
    return user, ig, fb, x


def _post(db, post_id) -> Post:
    db.expire_all()
    return db.get(Post, uuid.UUID(post_id))


def _kind(db, post_id, conn):
    return ((_post(db, post_id).per_connection_settings or {}).get(str(conn.id)) or {}).get("post_type")


async def _create(**kw):
    from app.mcp.tools_drafts import create_draft

    kw.setdefault("parts", [{"text": "Launch day"}])
    return await create_draft(**kw)


async def _update(**kw):
    from app.mcp.tools_drafts import update_draft

    return await update_draft(**kw)


def test_the_kinds_come_from_the_catalog():
    assert networks.post_types("instagram") == tuple(t.id for t in PROVIDERS["instagram"].post_types())
    assert "reel" in networks.post_types("facebook") and "carousel" not in networks.post_types("facebook")
    assert networks.post_types("x") == ()


async def test_create_sets_it_on_the_accounts_that_offer_it(db, fake_redis, accounts):
    user, ig, fb, x = accounts
    body = await _create(connection_ids=[str(ig.id), str(x.id)], post_type="reel")
    draft = body["draft"]

    assert _kind(db, draft["id"], ig) == "reel"  # the primary too
    assert _kind(db, draft["id"], x) is None  # X has one kind: skipped
    by_id = {a["connection_id"]: a for a in draft["accounts"]}
    assert by_id[str(ig.id)]["post_type"] == "reel"
    assert "post_type" not in by_id[str(x.id)]


async def test_a_one_account_draft_shows_its_kind(db, fake_redis, accounts):
    _, ig, _, _ = accounts
    draft = (await _create(connection_ids=[str(ig.id)], post_type="story"))["draft"]
    assert _kind(db, draft["id"], ig) == "story" and draft["post_type"] == "story"


async def test_a_kind_no_account_offers_is_refused(db, fake_redis, accounts):
    user, _, fb, x = accounts
    with pytest.raises(ToolError) as raised:
        await _create(connection_ids=[str(fb.id), str(x.id)], post_type="carousel")
    error = json.loads(str(raised.value))
    assert error["code"] == "invalid_argument" and error["capability"] == "post_type"
    assert "instagram" in error["networks"]
    assert [a["connection_id"] for a in error["accounts"]] == [str(fb.id)]
    assert db.query(Post).filter(Post.user_id == user.id).count() == 0


async def test_update_sets_and_clears_it(db, fake_redis, accounts):
    _, ig, fb, x = accounts
    draft = (await _create(connection_ids=[str(x.id), str(ig.id), str(fb.id)]))["draft"]
    assert _kind(db, draft["id"], ig) is None

    await _update(post_id=draft["id"], post_type="reel")
    assert (_kind(db, draft["id"], ig), _kind(db, draft["id"], fb)) == ("reel", "reel")

    await _update(post_id=draft["id"], post_type="")
    assert (_kind(db, draft["id"], ig), _kind(db, draft["id"], fb)) == (None, None)


async def test_posts_items_take_their_own_or_the_calls(db, fake_redis, accounts):
    _, ig, _, _ = accounts
    body = await _create(
        parts=None, connection_ids=[str(ig.id)], post_type="reel",
        posts=[{"parts": [{"text": "one"}]}, {"parts": [{"text": "two"}], "post_type": "story"}],
    )
    first, second = (d["id"] for d in body["drafts"])
    assert (_kind(db, first, ig), _kind(db, second, ig)) == ("reel", "story")


# --------------------------------------------------------------------------- #
# /api/v1 — the same operation
# --------------------------------------------------------------------------- #
async def _call(app, method, path, key, json=None):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        return await client.request(method, path, headers={"Authorization": f"Bearer {key}"}, json=json)


async def test_rest_creates_refuses_and_clears(fastapi_app, db, fake_redis, accounts):
    user, ig, fb, x = accounts
    _, key = api_keys.create_key(db, user, name="script", scopes=[SCOPE_PUBLISH])

    made = await _call(fastapi_app, "POST", "/api/v1/drafts", key, {
        "parts": [{"text": "hi"}], "connection_ids": [str(ig.id), str(x.id)], "post_type": "reel"})
    assert made.status_code == 201, made.text
    post_id = made.json()["draft"]["id"]
    assert _kind(db, post_id, ig) == "reel"

    refused = await _call(fastapi_app, "POST", "/api/v1/drafts", key, {
        "parts": [{"text": "hi"}], "connection_ids": [str(fb.id)], "post_type": "carousel"})
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "invalid_argument"

    cleared = await _call(fastapi_app, "PATCH", f"/api/v1/drafts/{post_id}", key, {"post_type": None})
    assert cleared.status_code == 200, cleared.text
    assert _kind(db, post_id, ig) is None
