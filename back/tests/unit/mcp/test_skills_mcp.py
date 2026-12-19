"""The user's skills in AI apps and the public API (
"list my skills", "apply my skill X", "write it in Postory with skill X").

``list_skills`` answers only the caller's own skills (the defaults seeded on the first
read), one named skill with its instructions in full and the list without them, which
``GET /api/v1/skills`` keeps; ``save_skill`` creates or changes one,
``delete_skill`` removes one; ``generate_image`` with ``skill`` binds it to the
quote and sends its text to the image model at the start (the price is the same);
``/api/v1/skills`` runs the same operations. The image provider is patched; no model is
called.
"""

from __future__ import annotations

import json
import uuid
from decimal import Decimal

import httpx
import pytest
from fastmcp.exceptions import ToolError

from app.mcp import tools_images
from app.mcp.tools_skills import delete_skill, list_skills, save_skill
from app.models.mcp_oauth import McpAuditEvent
from app.models.skill import Skill
from app.schemas.skill import CreateSkillRequest
from app.services import api_keys
from app.services.images import generate, jobs
from app.services.skill_defaults import DEFAULT_SKILLS
from app.services.skills import create_skill
from tests.factories import make_credit_purchase, make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import encoded, make_asset, store  # noqa: F401  (fixture imports)

pytestmark = pytest.mark.db


def _error(raised) -> dict:
    return json.loads(str(raised.value))


def _skill(db, user, name="Plain words", *, kind="general", instructions="Use short plain words.") -> Skill:
    return create_skill(db, user.id, CreateSkillRequest(
        name=name, description=f"When the user asks for {name}.", instructions=instructions, kind=kind,
    ))


def _turned_off(db, skill: Skill) -> Skill:
    skill.enabled = False
    db.commit()
    return skill


@pytest.fixture()
def owner(db, monkeypatch, fake_redis):
    user = make_user(db)
    as_caller(monkeypatch, db, user)
    return user


# --------------------------------------------------------------------------- #
# list_skills
# --------------------------------------------------------------------------- #
async def test_lists_the_defaults_and_own_skills_and_one_with_its_instructions(db, owner):
    stranger = make_user(db)
    _skill(db, stranger, "Theirs")
    await list_skills()
    mine = _skill(db, owner, "Plain words")

    body = await list_skills()

    slugs = [s["slug"] for s in body["skills"]]
    assert slugs == [d["slug"] for d in DEFAULT_SKILLS] + ["plain-words"]
    assert "theirs" not in slugs and body["count"] == len(slugs) and body["limit"] == 50
    assert body["skills_url"].endswith("/settings/skills")
    last = body["skills"][-1]
    facts = {
        "id": str(mine.id), "slug": "plain-words", "name": "Plain words", "kind": "general",
        "auto_apply": True, "always": False, "enabled": True, "is_default": False, "customized": False,
        "description": "When the user asks for Plain words.",
        "cover_asset_id": None, "cover_url": None, "cover_kept_from_auto_delete": None,
    }
    assert last == facts
    assert (await list_skills(skill="plain-words"))["skill"] == {**facts, "instructions": "Use short plain words."}
    assert not any("instructions" in s for s in body["skills"])


async def test_one_skill_tells_chatgpt_to_have_pictures_asked_by_name(owner, monkeypatch):
    from app.mcp import card_host

    assert "chatgpt_note" not in await list_skills(skill="video-director")
    monkeypatch.setattr(card_host, "_client_id", lambda: "chatgpt-web")
    monkeypatch.setattr(card_host, "_family", lambda cid: "chatgpt")
    assert (await list_skills(skill="video-director"))["chatgpt_note"] == card_host.CHATGPT_MENTION
    assert "chatgpt_note" not in await list_skills()


async def test_a_never_seeded_user_finds_a_default_by_its_slug_and_gets_one_set(db, owner):
    """A first call by name seeds the defaults and finds it; a later read adds nothing."""
    assert db.query(Skill).filter(Skill.user_id == owner.id).count() == 0

    found = (await list_skills(skill="viral-post"))["skill"]

    assert (found["is_default"], found["instructions"]) == (True, next(d["instructions"] for d in DEFAULT_SKILLS if d["slug"] == "viral-post"))
    first, again = await list_skills(), await list_skills()
    assert [s["id"] for s in first["skills"]] == [s["id"] for s in again["skills"]]
    assert db.query(Skill).filter(Skill.user_id == owner.id).count() == len(DEFAULT_SKILLS)


async def test_a_default_gone_never_comes_back_through_a_read(db, owner):
    """Seeded once (``skills_seeded_at``): a default row gone since stays gone."""
    await list_skills()
    db.query(Skill).filter(Skill.user_id == owner.id, Skill.slug == "viral-post").delete()
    db.commit()

    assert "viral-post" not in {s["slug"] for s in (await list_skills())["skills"]}
    with pytest.raises(ToolError):
        await list_skills(skill="viral-post")


async def test_a_first_save_never_takes_a_defaults_slug(db, owner):
    """The defaults come first, so no later read moves the new skill off its slug."""
    with pytest.raises(ToolError) as raised:
        await save_skill(name="Mine", slug="viral-post", instructions="Do it.")
    assert (_error(raised)["code"], _error(raised)["slug"]) == ("conflict", "viral-post")


async def test_the_chats_own_callers_keep_the_instructions(db, owner):
    """The list is cut for AI apps alone, never for Postory's own chat."""
    from app.agents.tools.account_data import chat_caller, run_op
    from app.mcp.skill_ops import run_list
    from app.services.studio_replies import _principal

    by_op = await run_op("list_skills", chat_caller({"_user_id": str(owner.id)}))
    for body in (by_op, run_list(_principal(owner), None)):
        assert [s["instructions"] for s in body["skills"]] == [d["instructions"] for d in DEFAULT_SKILLS]


async def test_one_by_id_or_slug_in_any_case(db, owner):
    mine = _skill(db, owner, "Plain words")

    by_id = await list_skills(skill=str(mine.id))
    by_slug = await list_skills(skill=" /Plain-Words ")

    assert by_id["skill"]["id"] == by_slug["skill"]["id"] == str(mine.id)
    assert "skills" not in by_id and by_id["skills_url"].endswith("/settings/skills")


async def test_another_users_or_an_unknown_skill_is_not_found_listing_own(db, owner):
    theirs = _skill(db, make_user(db), "Theirs")

    for wanted in (str(theirs.id), "theirs", "nope"):
        with pytest.raises(ToolError) as raised:
            await list_skills(skill=wanted)
        error = _error(raised)
        assert error["code"] == "not_found"
        assert [s["slug"] for s in error["skills"]] == [d["slug"] for d in DEFAULT_SKILLS]
        assert set(error["skills"][0]) == {"id", "slug", "name"}


# --------------------------------------------------------------------------- #
# save_skill / delete_skill
# --------------------------------------------------------------------------- #
async def test_save_without_a_skill_creates_and_with_one_changes_only_the_given(db, owner):
    made = await save_skill(name="Launch voice", description="Launch posts.", instructions="Lead with the date.",
                            kind="general", always=True)

    assert made["created"] is True
    assert made["skill"]["slug"] == "launch-voice" and made["skill"]["always"] is True

    changed = await save_skill(skill="launch-voice", instructions="Lead with the price.")

    assert changed["created"] is False and changed["skill"]["id"] == made["skill"]["id"]
    assert changed["skill"]["instructions"] == "Lead with the price."
    assert changed["skill"]["name"] == "Launch voice" and changed["skill"]["always"] is True


async def test_a_cover_says_it_is_kept_until_it_is_removed_and_the_library_drops_its_date(db, owner, store):
    from app.mcp.tools_media_library import list_media_library

    owner.media_library_retention_days = 30
    cover = make_asset(db, owner, store, name="cover.png")
    (before,) = (await list_media_library())["items"]

    made = (await save_skill(name="Hook", instructions="Open with a question.", cover_asset_id=str(cover.id)))["skill"]
    listed = (await list_skills(skill="hook"))["skill"]
    (held,) = (await list_media_library())["items"]
    bare = (await save_skill(skill="hook", cover_asset_id=""))["skill"]

    assert "auto_delete_at" in before and "auto_delete_at" not in held
    assert made["cover_kept_from_auto_delete"] is listed["cover_kept_from_auto_delete"] is True
    assert (bare["cover_asset_id"], bare["cover_kept_from_auto_delete"]) == (None, None)
    assert made["always"] is False and made["description"] == ""  # No description, still chosen by its text


async def test_save_refuses_a_new_skill_missing_fields_a_taken_slug_and_a_strangers(db, owner):
    _skill(db, owner, "Plain words")
    theirs = _skill(db, make_user(db), "Theirs")

    with pytest.raises(ToolError) as missing:
        await save_skill(name="Only a name")
    with pytest.raises(ToolError) as taken:
        await save_skill(name="Other", slug="plain-words", description="d", instructions="i")
    with pytest.raises(ToolError) as foreign:
        await save_skill(skill=str(theirs.id), name="Mine now")

    assert _error(missing)["code"] == "invalid_argument"
    assert set(_error(missing)["fields"]) == {"instructions"}  # "when to use" is optional
    assert _error(taken)["code"] == "conflict" and _error(taken)["slug"] == "plain-words"
    assert _error(foreign)["code"] == "not_found"
    db.expire_all()
    assert db.get(Skill, theirs.id).name == "Theirs"


async def test_delete_removes_own_and_never_a_strangers(db, owner):
    mine = _skill(db, owner, "Plain words").id
    theirs = _skill(db, make_user(db), "Theirs").id

    body = await delete_skill(skill="plain-words")
    with pytest.raises(ToolError) as raised:
        await delete_skill(skill=str(theirs))

    assert {k: body[k] for k in ("id", "slug", "name", "deleted")} == {
        "id": str(mine), "slug": "plain-words", "name": "Plain words", "deleted": True,
    }
    assert _error(raised)["code"] == "not_found"
    db.expire_all()
    assert db.get(Skill, mine) is None and db.get(Skill, theirs) is not None


async def test_a_default_is_turned_off_never_deleted(db, owner):
    """delete_skill on a default is `conflict`; save_skill enabled=false turns it off."""
    with pytest.raises(ToolError) as raised:
        await delete_skill(skill="fix-format")
    assert _error(raised)["code"] == "conflict" and _error(raised)["skill"]["slug"] == "fix-format"

    with pytest.raises(ToolError) as fixed:  # Its command is fixed
        await save_skill(skill="fix-format", slug="my-format")
    assert (_error(fixed)["code"], _error(fixed)["slug"], _error(fixed)["is_default"]) == (
        "conflict", "fix-format", True)

    off = await save_skill(skill="fix-format", enabled=False)
    assert (off["skill"]["enabled"], off["skill"]["is_default"]) == (False, True)
    listed = {s["slug"]: s for s in (await list_skills())["skills"]}
    assert listed["fix-format"]["enabled"] is False  # still listed

    bare = await save_skill(name="Bare", instructions="Do it.", always=True)
    assert (bare["skill"]["description"], bare["skill"]["always"]) == ("", True)


# --------------------------------------------------------------------------- #
# generate_image with a skill
# --------------------------------------------------------------------------- #
@pytest.fixture()
def painter(db, monkeypatch, fake_redis):
    """A user with credits; the provider records the prompt it got, the task is captured."""
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    as_caller(monkeypatch, db, user)
    seen = {"prompts": [], "enqueued": []}

    def fake(prompt, model, aspect, **kw):
        seen["prompts"].append(prompt)
        return generate.ProviderImage(data=encoded("PNG", (64, 64)), cost_usd=Decimal("0.0391"))

    monkeypatch.setattr(generate, "call_provider", fake)
    monkeypatch.setattr("app.tasks.images.generate_image.delay",
                        lambda gid, **kw: seen["enqueued"].append((gid, kw)))
    monkeypatch.setattr(tools_images, "WAIT_S", 0)
    return user, seen


async def test_generate_image_with_a_skill_sends_its_text_to_the_model_not_the_row(db, painter, store):
    user, seen = painter
    _skill(db, user, "Square avatar", kind="image", instructions="Square, subject centred, clean background.")
    plain = await tools_images.generate_image(prompt="a lime on a desk")

    quote = await tools_images.generate_image(prompt="a lime on a desk", skill="square-avatar")
    started = await tools_images.generate_image(confirmation_token=quote["confirmation_token"])

    assert quote["price_credits"] == plain["price_credits"]
    ((gid, kw),) = seen["enqueued"]
    assert gid == started["generation_id"] and kw["source"] == "mcp"
    assert "Square avatar: Square, subject centred, clean background." in kw["guidance"]
    # The tools wrote the row through their own session; run_generation rolls this one back
    # first (a worker's fresh session in production), so commit here or that rollback drops it.
    db.commit()
    assert jobs.run_generation(db, gid, guidance=kw["guidance"]) == "succeeded"
    assert seen["prompts"] == ["a lime on a desk" + kw["guidance"]]
    from app.models.image_generation import ImageGeneration

    db.expire_all()
    assert db.get(ImageGeneration, uuid.UUID(gid)).prompt == "a lime on a desk"


async def test_generate_image_refuses_an_unknown_or_video_skill_before_any_token(db, painter):
    user, seen = painter
    video = Skill(id=uuid.uuid4(), user_id=user.id, name="Reel", slug="reel", description="d",
                  instructions="i", kind="video")
    db.add(video)
    db.flush()

    with pytest.raises(ToolError) as unknown:
        await tools_images.generate_image(prompt="a lime", skill="nope")
    with pytest.raises(ToolError) as wrong_kind:
        await tools_images.generate_image(prompt="a lime", skill="reel")

    assert _error(unknown)["code"] == "not_found"
    assert _error(wrong_kind)["code"] == "invalid_argument"
    assert seen["enqueued"] == []


# --------------------------------------------------------------------------- #
# /api/v1/skills
# --------------------------------------------------------------------------- #
async def _call(app, method: str, path: str, key: str | None = None, body: dict | None = None) -> httpx.Response:
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        return await client.request(method, path, headers=headers, json=body)


async def test_rest_list_get_create_patch_delete_through_the_guard(fastapi_app, db, fake_redis):
    user = make_user(db)
    _skill(db, make_user(db), "Theirs")
    _, key = api_keys.create_key(db, user, name="script", scopes=[])

    listed = await _call(fastapi_app, "GET", "/api/v1/skills", key)
    made = await _call(fastapi_app, "POST", "/api/v1/skills", key,
                       {"name": "Launch voice", "description": "Launch posts.", "instructions": "Lead with the date."})
    one = await _call(fastapi_app, "GET", "/api/v1/skills/launch-voice", key)
    patched = await _call(fastapi_app, "PATCH", "/api/v1/skills/launch-voice", key, {"always": True})
    # Use automatically off: only its /slug applies it.
    manual = await _call(fastapi_app, "PATCH", "/api/v1/skills/launch-voice", key, {"auto_apply": False})
    removed = await _call(fastapi_app, "DELETE", f"/api/v1/skills/{made.json()['skill']['id']}", key)
    gone = await _call(fastapi_app, "GET", "/api/v1/skills/launch-voice", key)

    assert listed.status_code == 200, listed.text
    assert [(s["slug"], s["instructions"]) for s in listed.json()["skills"]] == [
        (d["slug"], d["instructions"]) for d in DEFAULT_SKILLS]  # whole, and never another user's
    assert made.status_code == 201, made.text
    assert made.json()["created"] is True
    assert one.status_code == 200 and one.json()["skill"]["instructions"] == "Lead with the date."
    assert patched.status_code == 200 and patched.json()["skill"]["always"] is True
    assert manual.status_code == 200, manual.text
    assert (manual.json()["skill"]["always"], manual.json()["skill"]["auto_apply"]) == (True, False)
    assert made.json()["skill"]["auto_apply"] is True
    assert removed.status_code == 200 and removed.json()["deleted"] is True
    assert gone.status_code == 404 and gone.headers["content-type"] == "application/problem+json"
    assert gone.json()["code"] == "not_found"
    audits = db.query(McpAuditEvent).filter(McpAuditEvent.user_id == user.id, McpAuditEvent.tool.like("%_skill%")).all()
    assert {a.tool for a in audits} == {"list_skills", "save_skill", "delete_skill"}
    assert {a.transport for a in audits} == {"rest"}


async def test_rest_sets_replaces_and_removes_a_cover(fastapi_app, db, fake_redis):
    user = make_user(db)
    _, key = api_keys.create_key(db, user, name="script", scopes=[])
    one, two, video = make_asset(db, user), make_asset(db, user), make_asset(db, user, name="v.mp4", media_type="video")
    theirs = make_asset(db, make_user(db))
    db.commit()
    body = {"name": "Launch voice", "instructions": "Lead with the date.", "description": "Launch posts."}

    async def patch(**fields):
        resp = await _call(fastapi_app, "PATCH", "/api/v1/skills/launch-voice", key, fields)
        assert resp.status_code == 200, resp.text
        return resp.json()["skill"]["cover_asset_id"], resp.json()["skill"]["cover_url"]

    made = await _call(fastapi_app, "POST", "/api/v1/skills", key, {**body, "cover_asset_id": str(one.id)})
    assert made.status_code == 201, made.text
    assert (made.json()["skill"]["cover_asset_id"], made.json()["skill"]["cover_url"]) == (str(one.id), one.public_url)
    assert await patch(cover_asset_id=str(two.id)) == (str(two.id), two.public_url)
    assert await patch(name="Voice") == await patch(name="Voice", cover_asset_id=None) == (str(two.id), two.public_url)
    listed = (await _call(fastapi_app, "GET", "/api/v1/skills", key)).json()["skills"]
    assert [s["cover_url"] for s in listed if s["slug"] == "launch-voice"] == [two.public_url]
    for bad in (video, theirs):
        for method, path, extra in (("PATCH", "/api/v1/skills/launch-voice", {}), ("POST", "/api/v1/skills", body)):
            refused = await _call(fastapi_app, method, path, key, {**extra, "cover_asset_id": str(bad.id)})
            assert refused.status_code == 404 and refused.json()["code"] == "media_not_found", refused.text
            assert refused.json()["asset_ids"] == [str(bad.id)]
    malformed = await _call(fastapi_app, "PATCH", "/api/v1/skills/launch-voice", key, {"cover_asset_id": "nope"})
    assert malformed.status_code in (400, 422) and malformed.json()["fields"] == ["cover_asset_id"], malformed.text
    assert await patch(cover_asset_id="") == (None, None)


async def test_save_skill_sets_and_removes_a_cover(db, owner):
    file, gone = make_asset(db, owner), make_asset(db, owner, deleted=True)
    _skill(db, owner, "Plain words")

    saved = await save_skill(skill="plain-words", cover_asset_id=str(file.id))
    assert saved["skill"]["cover_url"] == file.public_url
    assert (await save_skill(skill="plain-words", name="Plainer"))["skill"]["cover_asset_id"] == str(file.id)
    with pytest.raises(ToolError) as refused:
        await save_skill(skill="plain-words", cover_asset_id=str(gone.id))
    assert (_error(refused)["code"], _error(refused)["asset_ids"]) == ("media_not_found", [str(gone.id)])
    with pytest.raises(ToolError) as bad:
        await save_skill(skill="plain-words", cover_asset_id="nope")
    assert (_error(bad)["code"], _error(bad)["fields"]) == ("invalid_argument", ["cover_asset_id"])
    removed = await save_skill(skill="plain-words", cover_asset_id="")
    assert (removed["skill"]["cover_asset_id"], removed["skill"]["cover_url"]) == (None, None)


async def test_rest_refuses_no_key_and_a_taken_slug_409(fastapi_app, db, fake_redis):
    user = make_user(db)
    _skill(db, user, "Plain words")
    _, key = api_keys.create_key(db, user, name="script", scopes=[])

    assert (await _call(fastapi_app, "GET", "/api/v1/skills")).status_code == 401
    taken = await _call(fastapi_app, "POST", "/api/v1/skills", key,
                        {"name": "x", "slug": "plain-words", "description": "d", "instructions": "i"})

    assert taken.status_code == 409 and taken.json()["code"] == "conflict"


def test_rest_routes_take_the_tools_scope_and_bucket(fastapi_app):
    from app.api.routes.v1 import OPERATION_KEY, public_routes
    from app.api.v1_invoke import operation_spec
    from app.mcp.registry import TOOL_MANIFEST

    routes = [r for r in public_routes(fastapi_app) if r.path_format.startswith("/api/v1/skills")]
    assert {(m, r.path_format) for r in routes for m in r.methods} == {
        ("GET", "/api/v1/skills"), ("GET", "/api/v1/skills/{skill}"), ("POST", "/api/v1/skills"),
        ("PATCH", "/api/v1/skills/{skill}"), ("DELETE", "/api/v1/skills/{skill}"),
    }
    for route in routes:
        spec = operation_spec(route.openapi_extra[OPERATION_KEY])
        assert spec is TOOL_MANIFEST[route.openapi_extra[OPERATION_KEY]]


async def test_the_built_in_video_director_is_listed_read_whole_and_by_part(db, owner, fastapi_app):
    """("…"):
    the chat's built-in Video Director and its parts (``use_skill`` part) reach an AI app and the API."""
    from app.services.skill_defaults import INTERNAL_SKILLS
    from app.services.video_director import app_skill, parts

    director = INTERNAL_SKILLS[0]
    first = director["parts"][0]
    listed = await list_skills()
    assert [b["slug"] for b in listed["built_in"]] == [director["slug"]]
    assert "instructions" not in listed["built_in"][0] and listed["count"] == len(listed["skills"])
    whole = (await list_skills(skill=director["slug"]))["skill"]
    # In the words of who reads it: an AI app's tools and cards, never the chat's actions.
    assert whole["built_in"] is True and whole["instructions"] == app_skill("app")["instructions"]
    assert "attach_media_from_chat" in whole["instructions"] and "references/" not in whole["instructions"]
    assert "terminal" not in whole["instructions"] and "skill=create-character" in whole["instructions"]
    assert [p["key"] for p in whole["parts"]] == [p["key"] for p in director["parts"]]
    read = await list_skills(skill=f"internal:{director['slug']}", part=first["key"])
    assert read["part"] == {"key": first["key"], "title": first["title"], "text": parts("app")[0]["text"]}
    with pytest.raises(ToolError) as raised:
        await list_skills(skill=director["slug"], part="no-such-part")
    assert _error(raised)["code"] == "not_found" and first["key"] in _error(raised)["parts"]
    with pytest.raises(ToolError) as raised:
        await list_skills(part=first["key"])
    assert _error(raised)["code"] == "invalid_argument"

    _, key = api_keys.create_key(db, make_user(db), name="script", scopes=[])
    rest = await _call(fastapi_app, "GET", f"/api/v1/skills/{director['slug']}?part={first['key']}", key)
    assert rest.status_code == 200, rest.text
    assert rest.json()["part"]["text"] == parts("plugin")[0]["text"]
