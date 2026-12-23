"""``put_image_on_background`` and ``POST /api/v1/images/background``: the app's own renderer behind an
AI app, R2 is moto. Made, changed, taken off; in a draft's own place, never on a scheduled post."""

from __future__ import annotations

import io
import uuid

import httpx
import pytest
from fastmcp.exceptions import ToolError
from PIL import Image

from app.mcp.tools_backdrops import put_image_on_background
from app.models.element import Element
from app.models.media_asset import MediaAsset
from app.services import api_keys
from app.services.media_library_attach import attach_from_library
from app.services.media_library_uploads import save_file
from tests.factories import make_credit_purchase, make_post, make_user
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import error

pytestmark = pytest.mark.db


@pytest.fixture()
def writer(db, monkeypatch, fake_redis, r2):  # noqa: F811
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    as_caller(monkeypatch, db, user)
    return user


def _file(db, user, color, name="shot.png") -> MediaAsset:
    out = io.BytesIO()
    Image.new("RGB", (640, 400), color).save(out, "PNG")
    db.commit()
    return save_file(db, user, out.getvalue(), file_name=name, mime_type="image/png", source="upload")[0]


async def _put(**fields) -> dict:
    return (await put_image_on_background(**fields)).structured_content


async def test_it_is_made_on_a_brand_element_changed_from_its_original_and_taken_off(db, writer):
    shot, brand = str(_file(db, writer, "white").id), str(_file(db, writer, "purple", "brand.png").id)
    db.add(Element(user_id=writer.id, slug="brand-bg", name="Brand", category="brand", text="",
                   asset_ids=[brand]))
    db.commit()
    answer = await put_image_on_background(image_id=shot, background="brand-bg")
    made = answer.structured_content
    assert made["backdrop"] == {"background": brand, "shape": "auto", "padding": 8, "corners": 4, "shadow": "soft"}
    assert made["original_id"] == shot and made["duplicate"] is False and "draft" not in made
    assert answer.content[1].type == "image"  # the app sees the picture
    smaller = await _put(image_id=made["asset"]["id"], padding=3)
    assert smaller["backdrop"] == {**made["backdrop"], "padding": 3} and smaller["original_id"] == shot
    assert (await _put(image_id=shot, background="brand-bg"))["asset"]["id"] == made["asset"]["id"]
    off = await _put(image_id=smaller["asset"]["id"], background="none")
    assert off["asset"]["id"] == shot and off["backdrop"] is None


async def test_replace_changes_the_draft_in_place_and_refuses_a_scheduled_post(db, writer):
    shot = _file(db, writer, "white")
    draft = make_post(db, writer, content="Look", status="draft")
    db.commit()
    media = attach_from_library(db, writer, draft.id, shot.id, alt_text="A chart")
    media_id = str(media.id)
    made = await _put(image_id=media_id, background="preset:dusk", replace=True)
    assert made["draft"]["media_id"] == media_id and made["draft"]["post_id"] == str(draft.id)
    db.refresh(media)
    assert (str(media.asset_id), media.alt_text) == (made["asset"]["id"], "A chart")

    draft.status = "scheduled"
    db.commit()
    for image, code in ((media_id, None), (str(shot.id), "media_not_found")):
        with pytest.raises(ToolError) as refused:
            await _put(image_id=image, background="preset:mint", replace=True)
        assert code is None or error(refused)["code"] == code
    db.refresh(media)
    assert str(media.asset_id) == made["asset"]["id"]


async def test_the_refusals_say_what_to_send(db, writer):
    shot, other = str(_file(db, writer, "white").id), str(_file(db, writer, "red", "b.png").id)
    db.add(Element(user_id=writer.id, slug="two", name="Two", category="brand", text="",
                   asset_ids=[shot, other]))
    db.commit()
    stranger = str(_file(db, make_user(db), "blue").id)
    for ask, code in (({"image_id": shot}, "background_required"),
                      ({"image_id": shot, "background": "preset:nope"}, "background_not_found"),
                      ({"image_id": shot, "background": stranger}, "background_not_found"),
                      ({"image_id": stranger, "background": "preset:dusk"}, "image_not_found"),
                      ({"image_id": str(uuid.uuid4()), "background": "preset:dusk"}, "image_not_found"),
                      ({"image_id": shot, "background": "two"}, "background_which")):
        with pytest.raises(ToolError) as refused:
            await _put(**ask)
        assert error(refused)["code"] == code
    assert error(refused)["images"] == [shot, other]


async def test_the_api_makes_the_same_file_and_refuses_a_setting_out_of_range(fastapi_app, db, writer):
    shot = str(_file(db, writer, "white").id)
    _, secret = api_keys.create_key(db, writer, name="backdrop", scopes=[])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(fastapi_app), base_url="http://test",
                                 headers={"Authorization": f"Bearer {secret}"}) as http:
        body = {"image_id": shot, "background": "preset:ocean", "shape": "1:1", "padding": 0}
        done = await http.post("/api/v1/images/background", json=body)
        assert done.status_code == 200, done.text
        assert done.json()["backdrop"]["padding"] == 0
        assert done.json()["asset"]["width"] == done.json()["asset"]["height"]
        assert (await _put(**body))["asset"]["id"] == done.json()["asset"]["id"]
        wide = await http.post("/api/v1/images/background", json={**body, "padding": 31})
        assert wide.status_code == 422
        unnamed = await http.post("/api/v1/images/background", json={"image_id": shot})
        assert (unnamed.status_code, unnamed.json()["code"]) == (422, "background_required")
        assert "/api/v1/elements" in unnamed.json()["hint"]
