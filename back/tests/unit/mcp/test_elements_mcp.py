"""The user's Elements in AI apps and the public API.

``list_elements`` answers only the caller's own items with their text and images;
``save_element`` creates or changes one, ``delete_element`` removes one and leaves
its images in the library; ``/api/v1/elements`` runs the same operations.
"""

from __future__ import annotations

import json
import uuid

import pytest
from fastmcp.exceptions import ToolError
from fastmcp.exceptions import ValidationError as McpValidationError

from app.mcp.input_validation import validate_tool_arguments
from app.mcp.tools_elements import delete_element, list_elements, save_element
from app.models.element import Element
from app.models.mcp_oauth import McpAuditEvent
from app.models.media_asset import MediaAsset
from app.schemas.element import CreateElementRequest
from app.services import api_keys, elements
from tests.factories import make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import make_asset, store  # noqa: F401  (fixture import)
from tests.unit.mcp.test_skills_mcp import _call

pytestmark = pytest.mark.db


def _error(raised) -> dict:
    return json.loads(str(raised.value))


def _item(db, user, name="Brand name", **kw) -> Element:
    kw.setdefault("text", "Acme, a scheduling app")
    if kw.get("asset_ids"):
        kw.setdefault("category", "prop")
    return elements.create_element(db, user.id, CreateElementRequest(name=name, **kw))


@pytest.fixture()
def owner(db, monkeypatch, fake_redis):
    user = make_user(db)
    as_caller(monkeypatch, db, user)
    return user


# --------------------------------------------------------------------------- #
# list_elements
# --------------------------------------------------------------------------- #
async def test_a_held_image_says_it_is_kept_and_the_library_drops_its_date(db, owner, store):
    from app.mcp.tools_media_library import list_media_library

    owner.media_library_retention_days = 30
    logo = make_asset(db, owner, store, name="logo.png")
    (before,) = (await list_media_library())["items"]

    saved = (await save_element(name="Logo", category="brand", asset_ids=[str(logo.id)]))["item"]
    listed = (await list_elements())["items"][0]
    (after,) = (await list_media_library())["items"]

    assert "auto_delete_at" in before and "auto_delete_at" not in after
    assert saved["images"][0]["kept_from_auto_delete"] is listed["images"][0]["kept_from_auto_delete"] is True


async def test_one_by_id_or_slug_and_a_strangers_is_not_found_listing_own(db, owner):
    theirs = _item(db, make_user(db), "Theirs")
    mine = _item(db, owner)

    for wanted in (str(mine.id), " $Brand-Name "):
        assert (await list_elements(item=wanted))["item"]["id"] == str(mine.id)
    for wanted in (str(theirs.id), "theirs"):
        with pytest.raises(ToolError) as raised:
            await list_elements(item=wanted)
        error = _error(raised)
        assert error["code"] == "not_found"
        assert error["items"] == [{"id": str(mine.id), "slug": "brand-name", "name": "Brand name"}]


# --------------------------------------------------------------------------- #
# save_element / delete_element
# --------------------------------------------------------------------------- #
async def test_a_picture_saved_by_its_name_alone_is_completed_never_saved_twice(db, owner, store):
    """The card's button saves a hero with no text; the AI app then saves the same picture with its look."""
    from app.mcp import image_ops

    sheet = make_asset(db, owner, store, name="sheet.png")
    ids = [str(sheet.id)]
    first = await save_element(name="Baker Tom", category="character", asset_ids=ids)
    again = await save_element(name="Baker", slug="baker", category="character", asset_ids=ids, text="A baker, 35")
    pressed = await save_element(name="Tom", category="character", asset_ids=ids)

    assert first["created"] is True and "note" not in first
    for body in (again, pressed):
        assert body["created"] is False and body["note"]
        assert (body["item"]["id"], body["item"]["slug"], body["item"]["text"]) == (
            first["item"]["id"], "baker-tom", "A baker, 35")
    assert image_ops._saved_sheet(db, owner.id, "character", {"image": {"asset_id": ids[0]}})["slug"] == "baker-tom"
    assert image_ops._saved_sheet(db, owner.id, "location", {"image": {"asset_id": ids[0]}}) is None

    other = await save_element(name="Tom at home", category="character", asset_ids=ids, text="The same man in a robe")
    assert other["created"] is True  # two texts over one picture are two elements
    assert (await list_elements())["count"] == 2


async def test_save_creates_then_changes_only_the_given_fields(db, owner, store):
    logo = make_asset(db, owner, store, name="logo.png")

    made = await save_element(name="Brand name", text="Acme", category="prop", asset_ids=[str(logo.id)])
    renamed = await save_element(item="$brand-name", slug="$Acme", name="Acme", category="brand")
    no_text = await save_element(item="acme", text="")
    no_images = await save_element(item="acme", text="Acme again", asset_ids=[])

    assert (made["created"], made["item"]["slug"], made["item"]["category"]) == (True, "brand-name", "prop")
    assert (renamed["created"], renamed["item"]["slug"], renamed["item"]["text"]) == (False, "acme", "Acme")
    assert renamed["item"]["category"] == "brand" and no_text["item"]["category"] == "brand"
    assert [i["asset_id"] for i in no_text["item"]["images"]] == [str(logo.id)] and no_text["item"]["text"] == ""
    assert (no_images["item"]["images"], no_images["item"]["text"]) == ([], "Acme again")
    assert {made["item"]["id"], no_images["item"]["id"]} == {made["item"]["id"]}


async def test_save_refusals_carry_their_code_and_change_nothing(db, owner, store):
    _item(db, owner)
    other = make_user(db)
    theirs, their_file = _item(db, other, "Theirs").id, str(make_asset(db, other, store, name="x.png").id)
    my_file = str(make_asset(db, owner, store, name="anna.png").id)
    cases = [
        ({"name": "Anna", "asset_ids": [my_file]}, "invalid_argument", {"fields": ["category"]}),
        ({"name": "Anna", "text": "y", "category": "style"}, "invalid_argument", {"fields": ["category"]}),
        ({"name": "Only a name"}, "invalid_argument", {"fields": ["asset_ids", "text"]}),
        ({"text": "No name"}, "invalid_argument", {"fields": ["name"]}),
        ({"name": "x", "text": "y", "slug": "50-off"}, "invalid_argument", {"fields": ["slug"]}),
        ({"name": "x", "text": "y", "slug": "brand-name"}, "conflict", {"slug": "brand-name"}),
        ({"name": "x", "asset_ids": [their_file]}, "media_not_found", {"asset_ids": [their_file]}),
        ({"name": "x", "asset_ids": ["nope"]}, "invalid_argument", {}),
        ({"item": str(theirs), "name": "Mine now"}, "not_found", {}),
        ({"item": "brand-name"}, "invalid_argument", {}),
        ({"item": "brand-name", "text": ""}, "invalid_argument", {"fields": ["asset_ids", "text"]}),
    ]

    for args, code, fields in cases:
        with pytest.raises(ToolError) as raised:
            await save_element(**args)
        error = _error(raised)
        assert error["code"] == code, args
        assert {k: error[k] for k in fields} == fields, args

    db.expire_all()
    assert [i.text for i in elements.list_elements(db, owner.id)] == ["Acme, a scheduling app"]
    assert db.get(Element, theirs).name == "Theirs"


async def test_a_full_kit_takes_no_more_and_says_how_many(db, owner, monkeypatch):
    monkeypatch.setattr(elements, "MAX_ELEMENTS_PER_USER", 1)
    _item(db, owner)

    with pytest.raises(ToolError) as raised:
        await save_element(name="Second", text="x")

    assert (_error(raised)["code"], _error(raised)["limit"]) == ("conflict", 1)


async def test_delete_removes_own_keeps_its_file_and_never_a_strangers(db, owner, store):
    logo = make_asset(db, owner, store, name="logo.png").id
    mine = _item(db, owner, asset_ids=[logo]).id
    theirs = _item(db, make_user(db), "Theirs").id

    body = await delete_element(item="brand-name")
    with pytest.raises(ToolError) as raised:
        await delete_element(item=str(theirs))

    assert {k: body[k] for k in ("id", "slug", "name", "deleted")} == {
        "id": str(mine), "slug": "brand-name", "name": "Brand name", "deleted": True,
    }
    assert _error(raised)["code"] == "not_found"
    db.expire_all()
    assert db.get(Element, mine) is None and db.get(Element, theirs) is not None
    assert db.get(MediaAsset, logo) is not None


@pytest.mark.parametrize("tool,arguments", [
    ("list_elements", {"item": " "}),
    ("save_element", {"item": "  ", "name": "x", "text": "y"}),
])
def test_a_blank_item_is_invalid_never_a_list_or_a_new_one(tool, arguments):
    with pytest.raises(McpValidationError) as raised:
        validate_tool_arguments(tool, arguments)
    assert _error(raised)["code"] == "invalid_argument"


async def test_a_paused_ai_access_writes_nothing(db, owner):
    from datetime import datetime, timezone

    owner.mcp_access_paused_at = datetime.now(timezone.utc)
    db.commit()

    with pytest.raises(ToolError):
        await save_element(name="x", text="y")

    assert elements.list_elements(db, owner.id) == []


# --------------------------------------------------------------------------- #
# /api/v1/elements
# --------------------------------------------------------------------------- #
async def test_rest_list_get_create_patch_delete_through_the_guard(fastapi_app, db, fake_redis):
    user = make_user(db)
    _item(db, make_user(db), "Theirs")
    _, key = api_keys.create_key(db, user, name="script", scopes=[])

    made = await _call(fastapi_app, "POST", "/api/v1/elements", key, {"name": "Our app", "text": "Acme"})
    listed = await _call(fastapi_app, "GET", "/api/v1/elements", key)
    one = await _call(fastapi_app, "GET", "/api/v1/elements/our-app", key)
    patched = await _call(fastapi_app, "PATCH", "/api/v1/elements/our-app", key, {"text": "Acme two"})
    removed = await _call(fastapi_app, "DELETE", f"/api/v1/elements/{made.json()['item']['id']}", key)
    gone = await _call(fastapi_app, "GET", "/api/v1/elements/our-app", key)

    assert made.status_code == 201, made.text
    assert made.json()["created"] is True
    assert [i["slug"] for i in listed.json()["items"]] == ["our-app"]
    assert one.json()["item"]["text"] == "Acme"
    assert patched.json()["item"]["text"] == "Acme two" and patched.json()["created"] is False
    assert removed.status_code == 200 and removed.json()["deleted"] is True
    assert gone.status_code == 404 and gone.headers["content-type"] == "application/problem+json"
    audits = db.query(McpAuditEvent).filter(
        McpAuditEvent.user_id == user.id, McpAuditEvent.tool.like("%element%"),
    ).all()
    assert {a.tool for a in audits} == {"list_elements", "save_element", "delete_element"}
    assert {a.transport for a in audits} == {"rest"}


async def test_rest_refusals_take_their_status(fastapi_app, db, fake_redis):
    user = make_user(db)
    _item(db, user)
    _, key = api_keys.create_key(db, user, name="script", scopes=[])
    cases = [
        ("POST", "", {"name": "x", "text": "y", "slug": "brand-name"}, 409, "conflict"),
        ("POST", "", {"name": "x"}, 422, "invalid_argument"),
        ("POST", "", {"name": "x", "asset_ids": [str(uuid.uuid4())]}, 404, "media_not_found"),
        ("POST", "", {"name": "x", "asset_ids": [str(uuid.uuid4()) for _ in range(5)]}, 422, None),
        ("POST", "", {"name": "x", "text": "y", "category": "style"}, 422, None),
        ("POST", "", {"name": "x", "text": "y" * 2001}, 422, None),
        ("POST", "", {"name": "x", "text": "y", "order": 1}, 422, None),
        ("PATCH", "/brand-name", {}, 422, "invalid_argument"),
        ("PATCH", "/%20", {"name": "x"}, 422, "invalid_argument"),
        ("DELETE", "/nope", None, 404, "not_found"),
    ]

    assert (await _call(fastapi_app, "GET", "/api/v1/elements")).status_code == 401
    for method, path, body, status, code in cases:
        answer = await _call(fastapi_app, method, f"/api/v1/elements{path}", key, body)
        assert answer.status_code == status, (method, path, answer.text)
        assert code is None or answer.json()["code"] == code, answer.text
    assert len(elements.list_elements(db, user.id)) == 1
