"""Post labels on MCP and ``/api/v1``: the
user's labels (the app's tags) through the app's own writer (``services/post_labels``).

* a label made with a colour goes on a draft by name, is renamed and recoloured,
  and its delete leaves the draft; ``label_name_taken`` names the label;
* a read-only grant is refused ``scope_required``;
* ``/api/v1/labels`` runs the same operations with the same statuses.
(Chat presets, once tested here too, were removed)
"""

from __future__ import annotations

import json

import httpx
import pytest
from fastmcp.exceptions import ToolError

from app.models.post_label import PostLabel, PostLabelLink
from app.services import api_keys
from tests.factories import make_post, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db


def _error(raised) -> dict:
    return json.loads(str(raised.value))


@pytest.fixture()
def owner(db, monkeypatch, fake_redis):
    user = make_user(db)
    x = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    db.commit()
    as_caller(monkeypatch, db, user)
    return user, x


async def test_a_read_only_grant_is_refused_scope_required(db, monkeypatch, fake_redis):
    from app.mcp.registry import SCOPE_READ
    from app.mcp.tools_labels import delete_label, save_label

    user = make_user(db)
    db.commit()
    as_caller(monkeypatch, db, user, scopes=[SCOPE_READ])
    for call in (save_label(name="Launch"), delete_label(label="Launch")):
        with pytest.raises(ToolError) as refused:
            await call
        assert _error(refused)["code"] == "scope_required"


# --------------------------------------------------------------------------- #
# labels
# --------------------------------------------------------------------------- #
async def test_a_label_made_put_on_a_draft_renamed_recoloured_and_deleted(db, owner):
    from app.mcp.tools_drafts import update_draft
    from app.mcp.tools_labels import delete_label, list_labels, save_label

    user, x = owner
    post = make_post(db, user, content="Launch day", social_connection_id=x.id)
    db.commit()

    made = await save_label(name="Launch", color="spot")
    label = made["label"]
    assert made["created"] is True and (label["name"], label["color"]) == ("Launch", "spot")
    listed = await list_labels()
    assert listed["labels"] == [label] and listed["default_color"] == "idle" and "surface-blush" in listed["colors"]

    with pytest.raises(ToolError) as taken:
        await save_label(name="launch")
    assert (_error(taken)["code"], _error(taken)["label_id"]) == ("label_name_taken", label["id"])

    await update_draft(post_id=str(post.id), labels=["launch"])
    assert db.query(PostLabelLink).filter(PostLabelLink.post_id == post.id).count() == 1

    changed = (await save_label(label="LAUNCH", name="Launch week", color="run"))["label"]
    assert changed == {"id": label["id"], "name": "Launch week", "color": "run"}
    with pytest.raises(ToolError) as unknown:
        await save_label(label="Nope", color="ink")
    assert _error(unknown)["code"] == "not_found" and _error(unknown)["labels"] == [changed]

    gone = await delete_label(label=label["id"])
    gone.pop("acting_as", None)
    assert gone == {**changed, "deleted": True, "removed_from_posts": 1}
    db.expire_all()
    assert db.query(PostLabel).filter(PostLabel.user_id == user.id).count() == 0
    assert db.get(type(post), post.id) is not None  # the draft stays


# --------------------------------------------------------------------------- #
# /api/v1
# --------------------------------------------------------------------------- #
async def test_rest_label_routes_run_the_same_operations(db, owner):
    from app.main import app
    from app.mcp.registry import SCOPE_DRAFTS, SCOPE_READ

    user, _x = owner
    _row_, secret = api_keys.create_key(db, user, name="ci", scopes=[SCOPE_READ, SCOPE_DRAFTS])
    db.commit()
    headers = {"Authorization": f"Bearer {secret}"}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        label = await client.post("/api/v1/labels", headers=headers, json={"name": "Launch", "color": "wait"})
        assert label.status_code == 201, label.text
        label_id = label.json()["label"]["id"]
        taken = await client.post("/api/v1/labels", headers=headers, json={"name": "LAUNCH"})
        assert (taken.status_code, taken.json()["code"], taken.json()["label_id"]) == (409, "label_name_taken", label_id)
        renamed = await client.patch("/api/v1/labels/launch", headers=headers, json={"name": "Week"})
        assert renamed.json()["label"]["name"] == "Week"
        assert (await client.get("/api/v1/labels", headers=headers)).json()["count"] == 1
        deleted = await client.delete(f"/api/v1/labels/{label_id}", headers=headers)
        assert deleted.status_code == 200 and deleted.json()["removed_from_posts"] == 0
