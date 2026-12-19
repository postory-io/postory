"""The web Media page on MCP and ``/api/v1``:
folders, file moves, order, keep and alt, Media settings; REST's direct upload,
deletes and previews. Per transport: MCP never deletes a library
file nor sets what deletes one at once; ``/api/v1`` may. R2 is a dict (``store``).
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastmcp.exceptions import ToolError
from sqlalchemy import update

from app.models.element import Element
from app.models.media_asset import MediaAsset
from app.models.media_folder import MediaFolder
from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.skill import Skill
from app.services import api_keys
from tests.factories import make_post, make_post_media, make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._media_support import error, make_asset, solo, store  # noqa: F401  (fixture imports)

pytestmark = pytest.mark.db

OLD = datetime.now(timezone.utc) - timedelta(days=60)


def _folder(db, user, name, parent=None) -> MediaFolder:
    folder = MediaFolder(user_id=user.id, name=name, parent_id=parent.id if parent else None)
    db.add(folder)
    db.flush()
    return folder


def _on_old_draft(db, user, connection, asset):
    """``asset`` on a draft last edited two months ago: due under a 7-day drafts period."""
    post = make_post(db, user, social_connection_id=connection.id)
    media = make_post_media(db, post, asset_id=asset.id)
    db.execute(update(Post).where(Post.id == post.id).values(updated_at=OLD))
    db.execute(update(PostMedia).where(PostMedia.id == media.id).values(created_at=OLD))
    user.media_draft_retention_days = 7
    user.media_draft_retention_from = OLD - timedelta(days=1)
    db.flush()
    return post


async def _call(app, method, path, key, json_body=None, params=None) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        return await client.request(
            method, path, headers={"Authorization": f"Bearer {key}"}, json=json_body, params=params,
        )


# --------------------------------------------------------------------------- #
# MCP
# --------------------------------------------------------------------------- #
async def test_folders_make_answer_an_existing_one_rename_and_delete(db, fake_redis, solo, store):
    from app.mcp.tools_media_library import delete_media_folder, save_media_folder

    user, _ = solo
    made = await save_media_folder(name="Launch")
    assert made["created"] is True and made["folder"]["name"] == "Launch"
    again = await save_media_folder(name="launch")
    assert again["already_exists"] is True and again["folder"]["id"] == made["folder"]["id"]
    child = await save_media_folder(name="Day 1", parent="Launch")
    assert child["folder"]["parent_id"] == made["folder"]["id"]
    _folder(db, user, "Taken")
    with pytest.raises(ToolError) as raised:
        await save_media_folder(name="Taken", folder="Launch")
    assert error(raised)["code"] == "media_folder_exists"
    renamed = await save_media_folder(name="Launch 2026", folder=made["folder"]["id"])
    assert renamed["folder"]["name"] == "Launch 2026"

    inner = db.get(MediaFolder, uuid.UUID(child["folder"]["id"]))
    files = [make_asset(db, user, store, name=f"f{i}.png", folder_id=inner.id) for i in range(2)]
    gone = await delete_media_folder(folder="Launch 2026")
    assert gone["files_moved"] == 2 and gone["folders_deleted"] == 2
    db.expire_all()
    assert all(db.get(MediaAsset, f.id).folder_id is None and db.get(MediaAsset, f.id).deleted_at is None
               for f in files)


async def test_another_users_folder_or_file_is_not_found_and_nothing_changes(db, fake_redis, solo, store):
    from app.mcp.tools_media_library import delete_media_folder, save_media_folder, update_library_media

    user, _ = solo
    other = make_user(db)
    theirs = _folder(db, other, "Theirs")
    their_file = make_asset(db, other, store)
    mine = make_asset(db, user, store)
    for call in (
        lambda: save_media_folder(name="X", folder=str(theirs.id)),
        lambda: save_media_folder(name="X", parent=str(theirs.id)),
        lambda: delete_media_folder(folder=str(theirs.id)),
        lambda: update_library_media(asset_ids=[str(mine.id)], folder=str(theirs.id)),
    ):
        with pytest.raises(ToolError) as raised:
            await call()
        assert error(raised)["code"] == "media_folder_not_found"
    with pytest.raises(ToolError) as raised:
        await update_library_media(asset_ids=[str(mine.id), str(their_file.id)], alt_text="x")
    assert error(raised)["code"] == "invalid_argument"  # alt is one file's
    with pytest.raises(ToolError) as raised:
        await update_library_media(asset_ids=[str(mine.id), str(their_file.id)], keep_in_library=True)
    assert error(raised)["code"] == "media_not_found" and error(raised)["asset_ids"] == [str(their_file.id)]
    with pytest.raises(ToolError) as raised:
        await update_library_media(asset_ids=[str(mine.id)], before=str(their_file.id))
    assert error(raised)["code"] == "media_not_found"
    db.expire_all()
    assert db.get(MediaFolder, theirs.id) is not None and db.get(MediaAsset, their_file.id).alt_text is None


async def test_move_order_alt_and_keep(db, fake_redis, solo, store):
    from app.mcp.tools_media_library import list_media_library, update_library_media

    user, _ = solo
    launch = _folder(db, user, "Launch")
    first = make_asset(db, user, store, name="first.png", age_s=20)
    second = make_asset(db, user, store, name="second.png", age_s=10, keep_in_library=False)
    moved = await update_library_media(asset_ids=[str(first.id), str(second.id)], folder="Launch")
    assert moved["changed"] == ["folder"] and {a["folder"]["name"] for a in moved["assets"]} == {"Launch"}
    ordered = await update_library_media(asset_ids=[str(first.id)], after=str(second.id))
    assert ordered["changed"] == ["order"]
    page = await list_media_library(folder="Launch")
    assert [i["file_name"] for i in page["items"]] == ["second.png", "first.png"]
    captioned = await update_library_media(asset_ids=[str(second.id)], alt_text="A rocket", keep_in_library=True)
    assert captioned["assets"][0]["alt_text"] == "A rocket" and captioned["assets"][0]["keep_in_library"] is True
    assert "keep theirs" in captioned["note"]
    cleared = await update_library_media(asset_ids=[str(second.id)], alt_text="")
    assert "alt_text" not in cleared["assets"][0]
    # A file outside the anchor's folder needs `folder` too.
    loose = make_asset(db, user, store, name="loose.png")
    with pytest.raises(ToolError) as raised:
        await update_library_media(asset_ids=[str(loose.id)], before=str(first.id))
    assert error(raised)["code"] == "invalid_argument" and error(raised)["asset_ids"] == [str(loose.id)]
    both = await update_library_media(asset_ids=[str(loose.id)], folder=str(launch.id), before=str(second.id))
    assert both["changed"] == ["folder", "order"]
    page = await list_media_library(folder="Launch")
    assert [i["file_name"] for i in page["items"]] == ["loose.png", "second.png", "first.png"]


async def test_a_file_is_renamed_with_its_extension_kept(db, fake_redis, solo, store):
    from app.mcp.tools_media_library import list_media_library, update_library_media

    user, _ = solo
    photo = make_asset(db, user, store, name="IMG_1.JPG")
    named = await update_library_media(asset_ids=[str(photo.id)], file_name="  Beach\n day ")
    assert named["changed"] == ["file_name"] and named["assets"][0]["file_name"] == "Beach day.JPG"
    same = await update_library_media(asset_ids=[str(photo.id)], file_name="Beach day.jpg")
    assert same["changed"] == [] and same["assets"][0]["file_name"] == "Beach day.JPG"
    page = await list_media_library(q="beach")
    assert [i["id"] for i in page["items"]] == [str(photo.id)]
    other = make_asset(db, user, store, name="b.png")
    for call in (
        lambda: update_library_media(asset_ids=[str(photo.id)], file_name=" .jpg"),
        lambda: update_library_media(asset_ids=[str(photo.id), str(other.id)], file_name="x"),
    ):
        with pytest.raises(ToolError) as raised:
            await call()
        assert error(raised)["code"] == "invalid_argument" and error(raised)["field"] == "file_name"


@pytest.mark.parametrize("current, name, want", [
    ("clip.mp4", "Launch", "Launch.mp4"),
    ("clip.mp4", "Launch.mp4", "Launch.mp4"),
    ("clip.mp4", "Launch.mov", "Launch.mp4"),  # never another format
    ("voice v2.5", "Intro", "Intro"),  # not an extension: none is made up
    ("a.webm", "x" * 300, "x" * 250 + ".webm"),
])
def test_a_rename_never_touches_the_extension(current, name, want):
    from app.services.media_types import renamed_file

    assert renamed_file(current, name) == want


async def test_keep_false_due_at_once_is_refused_on_mcp_with_nothing_applied(db, fake_redis, solo, store):
    from app.mcp.tools_media_library import update_library_media

    user, connection = solo
    _folder(db, user, "Launch")
    due = make_asset(db, user, store, name="due.png")
    fresh = make_asset(db, user, store, name="fresh.png")
    _on_old_draft(db, user, connection, due)
    with pytest.raises(ToolError) as raised:
        await update_library_media(asset_ids=[str(due.id), str(fresh.id)], keep_in_library=False, folder="Launch")
    body = error(raised)
    assert body["code"] == "media_delete_in_app" and body["asset_ids"] == [str(due.id)]
    assert body["media_settings_url"].endswith("/media-library?settings=1")
    db.expire_all()
    assert db.get(MediaAsset, due.id).keep_in_library is True and db.get(MediaAsset, due.id).folder_id is None
    assert db.get(MediaAsset, fresh.id).keep_in_library is True
    # Not due at once: done, its date shown.
    done = await update_library_media(asset_ids=[str(fresh.id)], keep_in_library=False)
    assert done["assets"][0]["keep_in_library"] is False


async def test_settings_lengthen_and_default_folder_but_never_shorten_on_mcp(db, fake_redis, solo, store):
    from app.mcp.tools_media_library import list_media_library, update_media_settings

    user, _ = solo
    _folder(db, user, "Launch")
    user.media_published_retention_days = 30
    db.flush()
    first = await list_media_library()
    assert first["settings"]["default_folder"] is None and first["settings"]["retention"]["published"] == 30
    assert set(first["settings"]["retention"]) == {"drafts", "published", "library"}
    longer = await update_media_settings(default_folder="Launch", retention={"published": 90})
    assert longer["default_folder"]["name"] == "Launch" and longer["retention"]["published"] == 90
    assert longer["changed"] == ["default_folder", "retention"]
    for shorter in ({"published": 30}, {"library": 365}, {"drafts": 7}):
        with pytest.raises(ToolError) as raised:
            await update_media_settings(default_folder="root", retention=shorter)
        assert error(raised)["code"] == "media_delete_in_app", shorter
    db.expire_all()
    assert user.media_default_folder_id is not None and user.media_published_retention_days == 90
    never = await update_media_settings(retention={"published": 0}, default_folder="root")
    assert never["retention"]["published"] == 0 and never["default_folder"] is None
    with pytest.raises(ToolError) as raised:
        await update_media_settings(retention={"library": 45})
    assert error(raised)["code"] in ("invalid_argument", "validation_failed")


def _commit_under_lock(monkeypatch, db, user, **columns):
    """Another save of the periods, committed while this call waited on the library lock: the
    row changes under the call's already-loaded ``user`` (the QA race, fix round 1)."""
    from sqlalchemy import text

    from app.services import media_library

    real = media_library._lock_library

    def lock_then_other_save(session, user_id):
        real(session, user_id)
        sets = ", ".join(f"{column} = :{column}" for column in columns)
        db.execute(text(f"UPDATE users SET {sets} WHERE id = :uid"), {**columns, "uid": user.id})

    monkeypatch.setattr(media_library, "_lock_library", lock_then_other_save)


async def test_a_period_saved_by_another_call_while_waiting_is_judged_not_shortened_past(
    db, fake_redis, solo, store, monkeypatch,
):
    from app.mcp.tools_media_library import update_media_settings

    user, _ = solo
    user.media_published_retention_days = 30
    db.flush()
    _commit_under_lock(monkeypatch, db, user, media_retention_days=0)  # REST: 30 → never
    with pytest.raises(ToolError) as raised:
        await update_media_settings(retention={"published": 90})  # never → 90 is shorter
    assert error(raised)["code"] == "media_delete_in_app"
    db.expire_all()
    # 90 never written (the refusal's rollback also undoes the stand-in "other save": one test session).
    assert user.media_published_retention_days != 90


async def test_keep_false_is_judged_on_the_periods_under_the_lock(db, fake_redis, solo, store, monkeypatch):
    from app.mcp.tools_media_library import update_library_media

    user, connection = solo
    asset = make_asset(db, user, store, name="old.png")
    _on_old_draft(db, user, connection, asset)
    user.media_draft_retention_days = 0  # never: not due when the call loads the user
    db.flush()
    _commit_under_lock(monkeypatch, db, user, media_draft_retention_days=7)
    with pytest.raises(ToolError) as raised:
        await update_library_media(asset_ids=[str(asset.id)], keep_in_library=False)
    assert error(raised)["code"] == "media_delete_in_app"
    db.expire_all()
    assert db.get(MediaAsset, asset.id).keep_in_library is True


async def test_root_is_general_even_beside_a_folder_named_root(db, fake_redis, solo, store):
    from app.mcp.tools_media_library import update_library_media, update_media_settings

    user, _ = solo
    named_root = _folder(db, user, "Root")
    file = make_asset(db, user, store, name="r.png", folder_id=named_root.id)
    general = await update_media_settings(default_folder="root")
    assert general["default_folder"] is None
    moved = await update_library_media(asset_ids=[str(file.id)], folder="root")
    assert "folder" not in moved["assets"][0]
    by_id = await update_media_settings(default_folder=str(named_root.id))
    assert by_id["default_folder"]["id"] == str(named_root.id)


async def test_files_moved_counts_only_live_files(db, fake_redis, solo, store):
    from app.mcp.tools_media_library import delete_media_folder

    user, _ = solo
    folder = _folder(db, user, "Old")
    gone = make_asset(db, user, store, name="gone.png", folder_id=folder.id)
    gone.deleted_at = datetime.now(timezone.utc)
    db.flush()
    answer = await delete_media_folder(folder="Old")
    assert answer["files_moved"] == 0


# --------------------------------------------------------------------------- #
# /api/v1
# --------------------------------------------------------------------------- #
@pytest.fixture()
def keyed(db):
    from tests.factories import make_x_connection

    user = make_user(db)
    connection = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    _, key = api_keys.create_key(db, user, name="library", scopes=[])
    return user, connection, key


async def test_rest_folders_files_and_settings_may_shorten(fastapi_app, db, fake_redis, store, keyed):
    user, connection, key = keyed
    made = await _call(fastapi_app, "POST", "/api/v1/media-library/folders", key, {"name": "Launch"})
    assert made.status_code == 201, made.text
    folder_id = made.json()["folder"]["id"]
    renamed = await _call(fastapi_app, "PATCH", f"/api/v1/media-library/folders/{folder_id}", key, {"name": "L2"})
    assert renamed.json()["folder"]["name"] == "L2"
    due = make_asset(db, user, store, name="due.png")
    _on_old_draft(db, user, connection, due)
    kept = await _call(fastapi_app, "PATCH", "/api/v1/media-library", key,
                       {"asset_ids": [str(due.id)], "keep_in_library": False, "folder": folder_id, "alt_text": None})
    assert kept.status_code == 200, kept.text
    asset = kept.json()["assets"][0]
    assert asset["keep_in_library"] is False and "auto_delete_at" in asset and asset["folder"]["name"] == "L2"
    user.media_library_retention_days = 365
    db.flush()
    preview = await _call(fastapi_app, "GET", "/api/v1/media-library/retention/preview", key,
                          params={"kind": "library", "days": 30})
    assert preview.status_code == 200 and preview.json()["files"] == 0
    shorter = await _call(fastapi_app, "PATCH", "/api/v1/media-library/settings", key,
                          {"retention": {"library": 30}, "default_folder": "L2"})
    assert shorter.status_code == 200, shorter.text
    assert shorter.json()["retention"]["library"] == 30 and shorter.json()["default_folder"]["id"] == folder_id
    gone = await _call(fastapi_app, "DELETE", f"/api/v1/media-library/folders/{folder_id}", key)
    assert gone.status_code == 200 and gone.json()["files_moved"] == 1


async def test_rest_upload_duplicate_confirm_and_deletes(fastapi_app, db, fake_redis, store, keyed, monkeypatch):
    user, connection, key = keyed
    monkeypatch.setattr("app.services.r2_storage.generate_presigned_upload_url",
                        lambda key, content_type, **kw: "https://presign.invalid/put")
    monkeypatch.setattr("app.services.media.checked_image_size", lambda key, size: (8, 8))
    monkeypatch.setattr("app.services.media_video.inspect_upload", lambda asset, size: False)
    twin = make_asset(db, user, store, name="twin.png", size=4096, content_etag="a" * 32)
    dup = await _call(fastapi_app, "POST", "/api/v1/media-library/upload", key,
                      {"file_name": "x.png", "mime_type": "image/png", "file_size": 4096, "content_md5": "A" * 32})
    assert dup.status_code == 201, dup.text
    assert dup.json()["duplicate"] is True and dup.json()["asset"]["id"] == str(twin.id) and "upload" not in dup.json()

    started = await _call(fastapi_app, "POST", "/api/v1/media-library/upload", key,
                          {"file_name": "new.png", "mime_type": "image/png", "file_size": 2048})
    assert started.status_code == 201, started.text
    body = started.json()
    assert body["upload"]["method"] == "PUT" and body["confirm"]["path"].endswith(f"/{body['asset_id']}/confirm")
    early = await _call(fastapi_app, "POST", f"/api/v1/media-library/{body['asset_id']}/confirm", key)
    assert early.status_code == 410 and early.json()["code"] == "upload_not_found"
    row = db.get(MediaAsset, uuid.UUID(body["asset_id"]))
    store["objects"][row.r2_key] = 2048
    confirmed = await _call(fastapi_app, "POST", f"/api/v1/media-library/{body['asset_id']}/confirm", key)
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["asset"]["source"] == "api" and confirmed.json()["duplicate"] is False

    post = make_post(db, user, social_connection_id=connection.id)
    make_post_media(db, post, asset_id=twin.id)
    preview = await _call(fastapi_app, "POST", "/api/v1/media-library/delete/preview", key,
                          {"asset_ids": [str(twin.id), str(uuid.uuid4())]})
    assert preview.json()["files"] == 1 and len(preview.json()["posts"]) == 1 and len(preview.json()["not_found"]) == 1
    held = await _call(fastapi_app, "DELETE", f"/api/v1/media-library/{twin.id}", key)
    assert held.status_code == 409 and held.json()["code"] == "asset_in_use"
    assert held.json()["post_ids"] == [str(post.id)]
    bulk = await _call(fastapi_app, "POST", "/api/v1/media-library/delete", key,
                       {"asset_ids": [str(twin.id), body["asset_id"]]})
    assert bulk.json()["in_use"][0]["id"] == str(twin.id) and bulk.json()["deleted"] == [body["asset_id"]]
    forced = await _call(fastapi_app, "DELETE", f"/api/v1/media-library/{twin.id}", key, params={"force": "true"})
    assert forced.status_code == 200 and forced.json()["deleted"] == str(twin.id)

    # A file only an element holds: refused the same way, no post named.
    logo = make_asset(db, user, store, name="logo.png")
    item = Element(user_id=user.id, name="Logo", slug="logo", asset_ids=[str(logo.id)])
    db.add(item)
    db.commit()
    named = [{"id": str(item.id), "name": "Logo"}]
    held = await _call(fastapi_app, "DELETE", f"/api/v1/media-library/{logo.id}", key)
    assert held.status_code == 409 and held.json()["code"] == "asset_in_use"
    assert (held.json()["post_ids"], held.json()["elements"]) == ([], named)
    preview = await _call(fastapi_app, "POST", "/api/v1/media-library/delete/preview", key, {"asset_ids": [str(logo.id)]})
    assert preview.json()["elements"] == named
    bulk = await _call(fastapi_app, "POST", "/api/v1/media-library/delete", key, {"asset_ids": [str(logo.id)]})
    assert bulk.json()["in_use"] == [{"id": str(logo.id), "post_ids": [], "elements": named, "skills": []}]
    forced = await _call(fastapi_app, "POST", "/api/v1/media-library/delete", key,
                         {"asset_ids": [str(logo.id)], "force": True})
    assert forced.json()["deleted"] == [str(logo.id)]

    # A skill's cover: the same, under `skills`.
    cover = make_asset(db, user, store, name="cover.png")
    skill = Skill(user_id=user.id, name="Hook", slug="hook", description="", instructions="x", cover_asset_id=cover.id)
    db.add(skill)
    db.commit()
    named = [{"id": str(skill.id), "name": "Hook"}]
    held = await _call(fastapi_app, "DELETE", f"/api/v1/media-library/{cover.id}", key)
    assert held.status_code == 409 and held.json()["code"] == "asset_in_use"
    assert (held.json()["post_ids"], held.json()["elements"], held.json()["skills"]) == ([], [], named)
    preview = await _call(fastapi_app, "POST", "/api/v1/media-library/delete/preview", key, {"asset_ids": [str(cover.id)]})
    assert preview.json()["skills"] == named
    bulk = await _call(fastapi_app, "POST", "/api/v1/media-library/delete", key, {"asset_ids": [str(cover.id)]})
    assert bulk.json()["in_use"] == [{"id": str(cover.id), "post_ids": [], "elements": [], "skills": named}]
    forced = await _call(fastapi_app, "DELETE", f"/api/v1/media-library/{cover.id}", key, params={"force": "true"})
    assert forced.status_code == 200 and forced.json()["deleted"] == str(cover.id)


async def test_rest_another_users_ids_are_not_found(fastapi_app, db, fake_redis, store, keyed):
    user, _, key = keyed
    other = make_user(db)
    theirs = _folder(db, other, "Theirs")
    file = make_asset(db, other, store)
    calls = [
        ("PATCH", f"/api/v1/media-library/folders/{theirs.id}", {"name": "x"}, None),
        ("DELETE", f"/api/v1/media-library/folders/{theirs.id}", None, None),
        ("POST", "/api/v1/media-library/folders", {"name": "x", "parent": str(theirs.id)}, None),
        ("PATCH", "/api/v1/media-library", {"asset_ids": [str(file.id)], "keep_in_library": True}, None),
        ("PATCH", "/api/v1/media-library/settings", {"default_folder": str(theirs.id)}, None),
        ("DELETE", f"/api/v1/media-library/{file.id}", None, {"force": "true"}),
        ("POST", f"/api/v1/media-library/{file.id}/confirm", None, None),
    ]
    for method, path, body, params in calls:
        answer = await _call(fastapi_app, method, path, key, body, params)
        assert answer.status_code == 404, (method, path, answer.text)
    bulk = await _call(fastapi_app, "POST", "/api/v1/media-library/delete", key, {"asset_ids": [str(file.id)]})
    assert bulk.json()["not_found"] == [str(file.id)]
    db.expire_all()
    assert db.get(MediaAsset, file.id).deleted_at is None and db.get(MediaFolder, theirs.id) is not None


def test_no_mcp_tool_deletes_a_library_file():
    import app.main  # noqa: F401 — fills TOOL_MANIFEST
    from app.api.v1_invoke import API_OPERATIONS
    from app.mcp.registry import TOOL_MANIFEST

    for name in ("delete_library_media", "bulk_delete_library_media", "library_upload"):
        assert name in API_OPERATIONS and name not in TOOL_MANIFEST
    assert json.dumps(sorted(TOOL_MANIFEST)).count("delete") == json.dumps(
        ["delete_element", "delete_feed", "delete_label", "delete_media_folder", "delete_set", "delete_skill",
         "delete_webhook"]).count("delete")
