"""Skill routes: list seeds the six defaults once, create,
read, update and delete work on the user's own skills only, a duplicate slug is 409.

Auth: the shared `user`/`as_user` fixtures drive real HTTP
through `client`, and `db` reads the rows straight back.
"""

from __future__ import annotations

import json
import uuid

import pytest

from app.models.skill import Skill
from app.services import settings_changes
from app.services.skill_defaults import DEFAULT_SKILLS
from tests.factories.users import auth_headers

DEFAULT_SLUGS = [d["slug"] for d in DEFAULT_SKILLS]
BODY = {"name": "Launch day", "description": "When the user announces a launch", "instructions": "Be concrete."}


@pytest.fixture(autouse=True)
def _seeded(request):
    """The user's defaults as the app's first list seeds them (a create names no language)."""
    if "user" in request.fixturenames:
        client, as_user = request.getfixturevalue("client"), request.getfixturevalue("as_user")
        client.get("/api/skills", headers=as_user)


def _create(client, headers, **body) -> dict:
    resp = client.post("/api/skills", json={**BODY, **body}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_list_seeds_the_defaults_once(client, db, user, as_user):
    first = client.get("/api/skills", headers=as_user)
    assert first.status_code == 200, first.text
    body = first.json()
    assert [s["slug"] for s in body["skills"]] == DEFAULT_SLUGS
    assert body["limit"] == 50
    assert [(s["name"], s["kind"], s["is_default"], s["always"], s["customized"]) for s in body["skills"]] == [
        (d["name"], d["kind"], True, d["always"], False) for d in DEFAULT_SKILLS]

    again = client.get("/api/skills", headers=as_user).json()
    assert [s["id"] for s in again["skills"]] == [s["id"] for s in body["skills"]]
    assert db.query(Skill).filter(Skill.user_id == user.id).count() == len(DEFAULT_SKILLS)


def test_a_default_is_turned_off_never_deleted(client, db, user, as_user):
    """The default reads as one; a delete is 409 skill_is_default; off and on by PUT."""
    listed = client.get("/api/skills", headers=as_user).json()["skills"]
    assert all(s["is_default"] and s["enabled"] for s in listed)
    hook = next(s for s in listed if s["slug"] == "fix-format")

    refused = client.delete(f"/api/skills/{hook['id']}", headers=as_user)
    assert refused.status_code == 409 and refused.json()["code"] == "skill_is_default"
    off = client.put(f"/api/skills/{hook['id']}", json={"enabled": False}, headers=as_user)
    assert off.status_code == 200 and off.json()["enabled"] is False
    db.expire_all()
    row = db.query(Skill).filter(Skill.id == hook["id"]).one()
    assert (row.enabled, row.is_default) == (False, True)

    bare = _create(client, as_user, name="Bare", description="", always=True)
    assert (bare["description"], bare["always"], bare["is_default"]) == ("", True, False)


def test_a_defaults_command_is_409(client, db, user, as_user):
    """The default's slug is fixed (the formatter reads it by slug)."""
    listed = client.get("/api/skills", headers=as_user).json()["skills"]
    default = next(s for s in listed if s["is_default"])
    resp = client.put(f"/api/skills/{default['id']}", json={"slug": "my-format"}, headers=as_user)
    assert resp.status_code == 409, resp.text
    assert resp.json()["code"] == "skill_slug_fixed"
    db.expire_all()
    assert db.query(Skill).filter(Skill.id == default["id"]).one().slug == "fix-format"
    same = client.put(f"/api/skills/{default['id']}", json={"slug": "fix-format", "name": "My format"},
                      headers=as_user)
    assert same.status_code == 200 and same.json()["name"] == "My format"


def test_create_read_update_delete(client, db, user, as_user):
    created = _create(client, as_user)
    assert created["slug"] == "launch-day"
    assert (created["kind"], created["always"]) == ("general", False)

    by_slug = client.get("/api/skills/Launch-Day", headers=as_user)
    assert by_slug.status_code == 200 and by_slug.json()["id"] == created["id"]
    assert client.get(f"/api/skills/{created['id']}", headers=as_user).json()["slug"] == "launch-day"

    resp = client.put(
        f"/api/skills/{created['id']}",
        json={"instructions": "Name the date.", "always": True, "kind": "image"},
        headers=as_user,
    )
    assert resp.status_code == 200, resp.text
    assert (resp.json()["instructions"], resp.json()["always"], resp.json()["kind"]) == (
        "Name the date.", True, "image",
    )
    db.expire_all()
    row = db.query(Skill).filter(Skill.id == created["id"]).one()
    assert (row.instructions, row.always, row.name) == ("Name the date.", True, "Launch day")

    assert client.delete(f"/api/skills/{created['id']}", headers=as_user).status_code == 204
    assert client.get(f"/api/skills/{created['id']}", headers=as_user).status_code == 404
    assert db.query(Skill).filter(Skill.id == created["id"]).count() == 0


def test_a_duplicate_slug_is_409(client, user, as_user):
    resp = client.post("/api/skills", json={**BODY, "slug": "fix-format"}, headers=as_user)
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == "A skill with this slug already exists"
    assert resp.json()["code"] == "skill_slug_taken"

    mine = _create(client, as_user, slug="mine")
    _create(client, as_user, slug="other")
    resp = client.put(f"/api/skills/{mine['id']}", json={"slug": "other"}, headers=as_user)
    assert resp.status_code == 409, resp.text
    assert resp.json()["code"] == "skill_slug_taken"


def test_a_bad_payload_is_422(client, user, as_user):
    assert client.post("/api/skills", json={**BODY, "slug": "Not Kebab"}, headers=as_user).status_code == 422
    assert client.post("/api/skills", json={**BODY, "instructions": "x" * 8001}, headers=as_user).status_code == 422
    assert client.post("/api/skills", json={**BODY, "description": "x" * 301}, headers=as_user).status_code == 422
    assert client.post("/api/skills", json={**BODY, "kind": "audio"}, headers=as_user).status_code == 422
    assert client.post("/api/skills", json={**BODY, "slug": str(uuid.uuid4())}, headers=as_user).status_code == 422


def test_the_cap_is_400(client, db, user, as_user, monkeypatch):
    from app.services import skills as svc

    monkeypatch.setattr(svc, "MAX_SKILLS_PER_USER", len(DEFAULT_SKILLS))
    resp = client.post("/api/skills", json=BODY, headers=as_user)
    assert resp.status_code == 400, resp.text
    assert resp.json()["code"] == "skill_limit_reached"


def test_another_users_skill_is_404(client, db, user, as_user, second_user):
    theirs = _create(client, auth_headers(second_user), slug="theirs")
    sid = theirs["id"]

    assert client.get(f"/api/skills/{sid}", headers=as_user).json()["code"] == "skill_not_found"
    assert client.get("/api/skills/theirs", headers=as_user).status_code == 404
    assert client.put(f"/api/skills/{sid}", json={"name": "mine now"}, headers=as_user).status_code == 404
    assert client.delete(f"/api/skills/{sid}", headers=as_user).status_code == 404
    assert client.delete(f"/api/skills/{uuid.uuid4()}", headers=as_user).status_code == 404
    assert "theirs" not in [s["slug"] for s in client.get("/api/skills", headers=as_user).json()["skills"]]

    db.expire_all()
    assert db.query(Skill).filter(Skill.id == sid).one().name == "Launch day"


def test_no_session_is_401(client):
    assert client.get("/api/skills").status_code == 401


def _undo(db, user, setting: dict) -> None:
    """The card's Undo, as the chat's log holds the card."""
    log = [{"ts": 1.0, "cards": [{"kind": "settings_change", "offer_id": "o1", "setting": setting}]}]
    settings_changes.undo_in_log(db, user, json.loads(json.dumps(log)), "o1")


def _switch(client, headers, skill: dict, enabled: bool) -> None:
    resp = client.put(f"/api/skills/{skill['id']}", json={"enabled": enabled}, headers=headers)
    assert resp.status_code == 200 and resp.json()["enabled"] is enabled, resp.text


def _listed(client, headers, slug: str) -> dict:
    skills = client.get("/api/skills", headers=headers).json()["skills"]
    return next(s for s in skills if s["slug"] == slug)


@pytest.mark.parametrize("enabled", [False, True])
def test_undo_of_a_skill_deleted_by_chat_keeps_its_switch(client, db, user, as_user, enabled):
    """A skill that was off comes back off."""
    skill = _create(client, as_user)
    _switch(client, as_user, skill, enabled)
    setting = settings_changes.skill_delete_change(user, skill["slug"])
    _undo(db, user, setting)
    assert _listed(client, as_user, skill["slug"])["enabled"] is enabled

    # Its slug taken since: the copy under a free slug keeps the switch too.
    setting = settings_changes.skill_delete_change(user, skill["slug"])
    _create(client, as_user, slug=skill["slug"], name="Other")
    _undo(db, user, setting)
    copy = db.query(Skill).filter(Skill.user_id == user.id, Skill.name == BODY["name"]).one()
    assert copy.slug != skill["slug"] and copy.enabled is enabled


def test_undo_of_a_skill_changed_by_chat_leaves_its_switch_alone(client, db, user, as_user):
    skill = _create(client, as_user)
    setting = settings_changes.skill_save_change(user, skill["slug"], {"instructions": "Two."})
    _switch(client, as_user, skill, False)
    _undo(db, user, setting)
    back = _listed(client, as_user, skill["slug"])
    assert (back["instructions"], back["enabled"]) == (BODY["instructions"], False)


def test_a_card_from_before_the_switch_was_kept_still_undoes(client, db, user, as_user):
    skill = _create(client, as_user)

    def old(setting: dict) -> dict:
        return {k: {f: x for f, x in v.items() if f != "enabled"} if isinstance(v, dict) else v
                for k, v in setting.items()}

    changed = old(settings_changes.skill_save_change(user, skill["slug"], {"instructions": "Two."}))
    _switch(client, as_user, skill, False)
    _undo(db, user, changed)
    back = _listed(client, as_user, skill["slug"])
    assert (back["instructions"], back["enabled"]) == (BODY["instructions"], False)
    _undo(db, user, old(settings_changes.skill_delete_change(user, skill["slug"])))
    assert _listed(client, as_user, skill["slug"])["enabled"] is True  # as it did
    made = old(settings_changes.skill_save_change(user, None, {"name": "Temp", "description": "t", "instructions": "t"}))
    _undo(db, user, made)
    assert db.query(Skill).filter(Skill.user_id == user.id, Skill.slug == "temp").first() is None
