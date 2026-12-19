"""A skill's own cover: a library image set, replaced and removed in Settings and by chat; only
the user's own live images; a held file is named at its delete and never taken by a cleanup; each chat change is
undone exactly. No model is called."""

from __future__ import annotations

import io
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from PIL import Image

from app.agents.graph.agent_v2 import validate
from app.agents.graph.agent_v2.actions import ManageAction
from app.agents.graph.agent_v2.calendar_adapters import settings_op
from app.agents.graph.manage_finalize import _settings_text
from app.agents.graph.pipeline import manage_settings
from app.agents.graph.pipeline.manage_schemas import ManageOperation
from app.agents.graph.pipeline.manage_settings import run_settings_ops
from app.agents.shared.constants import SETTINGS_CHANGES_KEY
from app.models.chat_attachment import ChatAttachment
from app.models.media_asset import MediaAsset
from app.models.skill import Skill
from app.services import settings_changes as changes
from app.services import skills as svc
from app.services.media_retention import eligible
from app.services.media_types import ALLOWED_VIDEO_TYPES
from app.services.skill_defaults import DEFAULT_SKILLS
from tests.factories import make_user
from tests.factories.adk_sessions import fake_adk  # noqa: F401
from tests.factories.users import auth_headers
from tests.integration.api.test_element_photos import chat  # noqa: F401  (fixture)
from tests.integration.api.test_chat_attachments_library import BUCKET, library_file
from tests.integration.api.test_chat_photo_turns import (  # noqa: F401  (fixtures)
    _graph_dispatch,
    dispatched,
    photo,
)
from tests.support.fakes.r2 import r2  # noqa: F401
from tests.support.fakes.redis import fake_redis  # noqa: F401

pytestmark = pytest.mark.integration

BODY = {"name": "Launch day", "description": "When the user announces a launch", "instructions": "Be concrete."}


@pytest.fixture(autouse=True)
def _seeded(client, as_user):
    client.get("/api/skills", headers=as_user)


def _create(client, headers, **body) -> dict:
    resp = client.post("/api/skills", json={**BODY, **body}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _cover(body: dict) -> tuple:
    return body["cover_asset_id"], body["cover_url"]


def _row(db, user, slug="launch-day") -> Skill | None:
    db.expire_all()
    return db.query(Skill).filter(Skill.user_id == user.id, Skill.slug == slug).first()


# Settings ---------------------------------------------------------------------------------------


def test_a_cover_is_set_replaced_kept_and_removed(client, db, user, as_user, r2):
    one, two = library_file(db, r2, user, b"one"), library_file(db, r2, user, b"two")
    made = _create(client, as_user, cover_asset_id=str(one.id))
    assert _cover(made) == (str(one.id), one.public_url)
    path = f"/api/skills/{made['id']}"

    def put(**body):
        resp = client.put(path, json=body, headers=as_user)
        assert resp.status_code == 200, resp.text
        return _cover(resp.json())

    assert put(cover_asset_id=str(two.id)) == (str(two.id), two.public_url)
    assert put(name="Renamed") == put(cover_asset_id=None) == (str(two.id), two.public_url)
    listed = {s["id"]: s for s in client.get("/api/skills", headers=as_user).json()["skills"]}
    assert _cover(listed[made["id"]]) == (str(two.id), two.public_url)
    assert _cover(client.get(path, headers=as_user).json()) == (str(two.id), two.public_url)
    assert put(cover_asset_id="") == (None, None)
    assert _cover(_create(client, as_user, name="Bare", cover_asset_id="")) == (None, None)
    assert [db.get(MediaAsset, a.id).deleted_at for a in (one, two)] == [None, None]  # the files stay


def test_a_write_is_committed(raw_client, db, user, r2):
    from app.database import SessionLocal

    file = library_file(db, r2, user, b"file")
    made = _create(raw_client, auth_headers(user), cover_asset_id=str(file.id))
    with SessionLocal() as fresh:
        assert fresh.get(Skill, uuid.UUID(made["id"])).cover_asset_id == file.id


def test_a_default_takes_a_cover_and_gets_its_art_back(client, db, user, as_user, r2):
    file = library_file(db, r2, user, b"file")
    before = [s["slug"] for s in client.get("/api/skills", headers=as_user).json()["skills"]]
    hook = _row(db, user, DEFAULT_SKILLS[0]["slug"])
    path = f"/api/skills/{hook.id}"
    set_ = client.put(path, json={"cover_asset_id": str(file.id)}, headers=as_user).json()
    assert _cover(set_) == (str(file.id), file.public_url) and set_["is_default"]
    listed = client.get("/api/skills", headers=as_user).json()["skills"]  # the seeding keeps it
    assert [s["slug"] for s in listed] == before and _cover(listed[0]) == (str(file.id), file.public_url)
    assert _cover(client.put(path, json={"cover_asset_id": ""}, headers=as_user).json()) == (None, None)


def test_only_the_users_own_live_images_are_taken(client, db, user, as_user, r2):
    pending = library_file(db, r2, user, b"pending")
    pending.status = "pending"
    deleted = library_file(db, r2, user, b"deleted")
    deleted.deleted_at = datetime.now(timezone.utc)
    db.commit()
    video = library_file(db, r2, user, b"video", mime="video/mp4", media_type="video")
    theirs = library_file(db, r2, make_user(db), b"theirs")
    mine = _create(client, as_user, cover_asset_id=str(library_file(db, r2, user, b"mine").id))
    for bad in (pending.id, deleted.id, video.id, theirs.id, uuid.uuid4()):
        for resp in (
            client.post("/api/skills", json={**BODY, "name": "N", "cover_asset_id": str(bad)}, headers=as_user),
            client.put(f"/api/skills/{mine['id']}", json={"name": "N", "cover_asset_id": str(bad)}, headers=as_user),
        ):
            assert resp.status_code == 422 and resp.json()["code"] == "skill_cover_unavailable", resp.text
    for bad in ("nope", 7, {}):
        resp = client.put(f"/api/skills/{mine['id']}", json={"cover_asset_id": bad}, headers=as_user)
        assert resp.status_code == 422 and resp.json()["detail"][0]["loc"][-1] == "cover_asset_id"
    kept = client.get(f"/api/skills/{mine['id']}", headers=as_user).json()
    assert (kept["name"], _cover(kept)) == ("Launch day", _cover(mine))
    other = client.put(f"/api/skills/{mine['id']}", json={"cover_asset_id": str(theirs.id)},
                       headers=auth_headers(make_user(db)))
    assert other.status_code == 404


def test_the_list_reads_its_covers_in_one_query(client, db, user, as_user, r2):
    from sqlalchemy import event

    for n in range(4):
        _create(client, as_user, name=f"S{n}", cover_asset_id=str(library_file(db, r2, user, b"%d" % n).id))
    seen: list[str] = []
    engine = db.get_bind()
    listen = lambda _c, _cur, sql, *_a: seen.append(sql)  # noqa: E731
    event.listen(engine, "before_cursor_execute", listen)
    try:
        listed = client.get("/api/skills", headers=as_user).json()["skills"]
    finally:
        event.remove(engine, "before_cursor_execute", listen)
    assert len([s for s in listed if s["cover_url"]]) == 4
    assert len([s for s in seen if "FROM media_assets" in s]) == 1


# The file it holds --------------------------------------------------------------------------------


def test_a_held_file_is_named_at_its_delete_then_forced(client, db, user, as_user, r2):
    file = library_file(db, r2, user, b"cover")
    skill = _create(client, as_user, cover_asset_id=str(file.id))
    named = [{"id": skill["id"], "name": "Launch day"}]

    preview = client.post("/api/media-library/delete/preview", json={"asset_ids": [str(file.id)]}, headers=as_user)
    assert (preview.json()["skills"], preview.json()["elements"]) == (named, [])
    refused = client.delete(f"/api/media-library/{file.id}", headers=as_user)
    assert refused.status_code == 409
    detail = refused.json()["detail"]
    assert (detail["code"], detail["post_ids"], detail["elements"], detail["skills"]) == ("asset_in_use", [], [], named)
    bulk = client.post("/api/media-library/delete", json={"asset_ids": [str(file.id)]}, headers=as_user).json()
    assert bulk["in_use"] == [{"id": str(file.id), "post_ids": [], "elements": [], "skills": named}]

    assert client.delete(f"/api/media-library/{file.id}?force=true", headers=as_user).status_code == 204
    read = client.get(f"/api/skills/{skill['id']}", headers=as_user).json()
    assert _cover(read) == (None, None)
    assert client.put(f"/api/skills/{skill['id']}", json={"name": "Still mine"}, headers=as_user).status_code == 200


def test_a_removed_cover_a_deleted_skill_and_another_users_skill_hold_nothing(client, db, user, as_user, r2):
    file, spare = library_file(db, r2, user, b"file"), library_file(db, r2, user, b"spare")
    skill = _create(client, as_user, cover_asset_id=str(file.id))
    client.put(f"/api/skills/{skill['id']}", json={"cover_asset_id": str(spare.id)}, headers=as_user)
    assert client.delete(f"/api/media-library/{file.id}", headers=as_user).status_code == 204
    assert client.delete(f"/api/skills/{skill['id']}", headers=as_user).status_code == 204
    theirs = svc.list_user_skills(db, make_user(db).id)[0]
    theirs.cover_asset_id = spare.id
    db.commit()
    assert client.delete(f"/api/media-library/{spare.id}", headers=as_user).status_code == 204


# The chat ---------------------------------------------------------------------------------------------


def _photo(db, user, r2, colour):
    photo_id = photo(db, user)
    buffer = io.BytesIO()
    Image.new("RGB", (40, 30), colour).save(buffer, "JPEG")
    r2.put_object(Bucket=BUCKET, Key=db.get(ChatAttachment, photo_id).r2_key, Body=buffer.getvalue())
    return photo_id


def _run(state, **fields):
    import asyncio

    state.pop(SETTINGS_CHANGES_KEY, None)
    out = asyncio.run(run_settings_ops(state, [ManageOperation(action=fields.pop("action", "save_skill"), **fields)]))
    return out, state[SETTINGS_CHANGES_KEY]


def _done(state, **fields) -> tuple[dict, str]:
    out, held = _run(state, **fields)
    assert (out["done"], out["failed"]) == (1, 0), held
    return held["cards"][0]["setting"], _settings_text(held, {})


def _state(chat, user):
    state = chat.state()
    state["_user_id"], state["_session_id"] = str(user.id), chat.sid
    return state


@pytest.fixture()
def photos(chat, db, user, r2, monkeypatch):
    """A chat with two photos; a rewrite of instructions would be a model call: none is made."""
    async def never(*_a):
        raise AssertionError("the cover alone rewrites no instructions")

    monkeypatch.setattr(manage_settings, "_skill_instructions", never)
    chat.send("here", attachment_ids=[_photo(db, user, r2, c) for c in ("red", "blue")])
    return _state(chat, user)


def test_a_chat_photo_becomes_the_cover_is_replaced_removed_and_each_undone(photos, client, db, user, as_user):
    made = _create(client, as_user)

    first, text = _done(photos, skill="launch-day", skill_cover=1)
    assert text == "The skill [[SET1]] has a new cover."
    red = _row(db, user).cover_asset_id
    asset = db.get(MediaAsset, red)
    assert asset.keep_in_library and asset.user_id == user.id
    assert _row(db, user).instructions == BODY["instructions"]
    assert (first["skill_before"]["cover_asset_id"], first["skill_after"]["cover_asset_id"]) == (None, str(red))

    replaced, _ = _done(photos, skill="/launch-day", skill_cover=2)
    blue = _row(db, user).cover_asset_id
    assert blue not in (None, red)
    with pytest.raises(changes.SettingRefused):  # an older card: the cover was changed since
        changes.undo(db, user, first)
    changes.undo(db, user, replaced)
    assert _row(db, user).cover_asset_id == red

    removed, text = _done(photos, skill="launch-day", skill_cover=0)
    assert text == "Removed the cover of the skill [[SET1]]." and _row(db, user).cover_asset_id is None
    changes.undo(db, user, removed)
    assert _row(db, user).cover_asset_id == red

    gone, _ = _done(photos, action="delete_skill", skill="launch-day")
    assert _row(db, user) is None
    changes.undo(db, user, gone)
    again = _row(db, user)
    assert again.cover_asset_id == red and str(again.id) != made["id"]
    changes.undo(db, user, first)  # set by chat: as it was before, no cover; its file stays
    assert _row(db, user).cover_asset_id is None and db.get(MediaAsset, red).deleted_at is None


def test_a_new_skill_takes_a_cover_and_a_rename_beside_one_says_both(photos, db, user):
    made, text = _done(photos, skill_name="Punchy", skill_instructions="Short lines.", skill_cover=1)
    assert text.startswith("Saved the skill") and made["skill_after"]["cover_asset_id"]
    assert _row(db, user, "punchy").cover_asset_id
    _, text = _done(photos, skill="punchy", skill_name="Punchier", skill_cover=2)
    assert text == "Updated the skill [[SET1]]. Its cover is new too."
    _, text = _done(photos, skill="punchy", skill_description="For launches", skill_cover=0)
    assert text == "Updated the skill [[SET1]]. Its cover is removed too."
    _done(photos, skill_name="Bare", skill_instructions="x", skill_cover=0)  # none to take off
    assert _row(db, user, "bare").cover_asset_id is None


def test_a_cover_deleted_since_is_left_out_of_the_undo(photos, client, db, user, as_user):
    _create(client, as_user)
    _done(photos, skill="launch-day", skill_cover=1)
    red = _row(db, user).cover_asset_id
    replaced, _ = _done(photos, skill="launch-day", skill_cover=2)
    assert client.delete(f"/api/media-library/{red}?force=true", headers=as_user).status_code == 204
    changes.undo(db, user, replaced)
    assert _row(db, user).cover_asset_id is None

    _done(photos, skill="launch-day", skill_cover=2)
    blue = _row(db, user).cover_asset_id
    gone, _ = _done(photos, action="delete_skill", skill="launch-day")
    assert client.delete(f"/api/media-library/{blue}", headers=as_user).status_code == 204
    changes.undo(db, user, gone)
    assert _row(db, user).cover_asset_id is None and _row(db, user).instructions == BODY["instructions"]


def test_a_card_from_before_covers_still_undoes_and_keeps_the_cover(photos, client, db, user, as_user, r2):
    skill = _create(client, as_user)
    card = changes.skill_save_change(user, "launch-day", {"name": "Renamed"})
    for view in (card["skill_before"], card["skill_after"]):
        del view["cover_asset_id"]
    file = library_file(db, r2, user, b"since")
    client.put(f"/api/skills/{skill['id']}", json={"cover_asset_id": str(file.id)}, headers=as_user)
    changes.undo(db, user, json.loads(json.dumps(card)))
    row = _row(db, user)
    assert (row.name, row.cover_asset_id) == ("Launch day", file.id)

    gone = changes.skill_delete_change(user, "launch-day")
    del gone["skill_before"]["cover_asset_id"]
    changes.undo(db, user, gone)
    assert _row(db, user).cover_asset_id is None


def test_what_cannot_be_a_cover_says_why_and_changes_nothing(chat, client, db, user, as_user, r2):
    video, [mime, *_] = photo(db, user), list(ALLOWED_VIDEO_TYPES)
    chat.send("these", attachment_ids=[photo(db, user), video])
    db.query(ChatAttachment).filter(ChatAttachment.id == video).update({"mime_type": mime})
    db.commit()
    _create(client, as_user)
    state = _state(chat, user)
    before = db.query(MediaAsset).filter(MediaAsset.user_id == user.id).count()

    def why(**fields):
        out, held = _run(state, **fields)
        assert out["done"] == 0
        return (held["asks"] or held["failures"])[0]

    assert "Photo 2 is a video: a cover is an image" in why(skill="launch-day", skill_cover=2)
    assert "no photo 9" in why(skill="launch-day", skill_cover=9)
    assert "has no cover of its own" in why(skill="launch-day", skill_cover=0)
    assert why(skill="nope", skill_cover=1)  # no photo joins the library for a skill that is not there
    assert "What should I change" in why(skill="launch-day")
    db.expire_all()
    assert db.query(MediaAsset).filter(MediaAsset.user_id == user.id).count() == before
    assert _row(db, user).cover_asset_id is None


def test_the_v2_action_is_checked_and_runs_as_the_same_op(photos):
    def codes(**fields):
        photos["_turn_message"] = "here"
        action = ManageAction(kind="manage", op="save_skill", settings_quote="here", **fields)
        return [(e["field"], e["code"]) for e in validate.check_settings(photos, 1, action)]

    assert codes(skill="launch-day", skill_cover=1) == codes(skill="launch-day", skill_cover=0) == []
    assert codes(skill="launch-day", skill_cover=4) == [("skill_cover", "no_such_photo")]
    op = ManageOperation(**settings_op(ManageAction(
        kind="manage", op="save_skill", skill="launch-day", skill_cover=0, settings_quote="here")))
    assert (op.action, op.skill, op.skill_cover, op.skill_change) == ("save_skill", "launch-day", 0, "")


def test_the_undo_button_restores_the_cover(photos, client, db, user, as_user):
    """The card as the API stores and answers it carries the cover."""
    from app.schemas.session import SettingSkill

    _create(client, as_user)
    setting, _ = _done(photos, skill="launch-day", skill_cover=1)
    shown = SettingSkill(**setting["skill_after"])
    assert shown.cover_asset_id == setting["skill_after"]["cover_asset_id"] is not None
