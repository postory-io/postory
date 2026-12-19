"""Skills in AI apps and the public API, the Codex review's fixes:

* a ``generate_image`` quote whose skill was deleted (or made a video skill) before
  the yes is refused ``quote_changed`` before its token is spent: no row, nothing queued
  or charged; a start that runs stamps the skill's ``last_used_at``;
* a supplied blank ``skill`` is ``invalid_argument`` on MCP and REST, never "no skill".
"""

from __future__ import annotations

import json

import pytest
from fastmcp.exceptions import ToolError

from app.mcp import confirm_store, skill_ops, tools_images
from app.mcp.errors import McpFailure
from app.mcp.input_validation import validate_tool_arguments
from app.models.image_generation import ImageGeneration
from app.models.skill import Skill
from app.services import api_keys
from app.services.skills import delete_skill
from tests.factories import make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._media_support import store  # noqa: F401  (fixture import)
from tests.unit.mcp.test_skills_mcp import _call, _skill, owner, painter  # noqa: F401  (fixtures)

pytestmark = pytest.mark.db


def _error(raised) -> dict:
    return json.loads(str(raised.value))


# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("change", ["deleted", "video"])
async def test_a_quote_whose_skill_went_away_is_refused_before_its_token_is_spent(db, painter, change):
    user, seen = painter
    skill = _skill(db, user, "Square avatar", kind="image", instructions="Square, centred.")
    quote = await tools_images.generate_image(prompt="a lime on a desk", skill="square-avatar")
    if change == "deleted":
        delete_skill(db, user.id, skill.id)
    else:
        db.query(Skill).filter(Skill.id == skill.id).update({Skill.kind: "video"})
        db.commit()

    with pytest.raises(ToolError) as raised:
        await tools_images.generate_image(confirmation_token=quote["confirmation_token"])

    assert _error(raised)["code"] == "quote_changed"
    assert seen["enqueued"] == []
    assert db.query(ImageGeneration).filter(ImageGeneration.user_id == user.id).count() == 0
    peeked = confirm_store.peek(quote["confirmation_token"])
    assert peeked is not None and peeked.get("state") == "approved"  # not spent


async def test_an_image_with_a_skill_stamps_it_used_when_the_worker_calls_the_provider(db, painter, store):
    """R2-10: the enqueue stamps nothing (a row closed in the queue used no
    skill); the worker stamps it as it calls the provider."""
    from app.tasks.images import generate_image as task

    user, seen = painter
    skill = _skill(db, user, "Square avatar", kind="image", instructions="Square, centred.")
    assert skill.last_used_at is None
    quote = await tools_images.generate_image(prompt="a lime on a desk", skill="square-avatar")

    await tools_images.generate_image(confirmation_token=quote["confirmation_token"])

    db.expire_all()
    ((gid, kw),) = seen["enqueued"]
    assert kw["skill_ids"] == [str(skill.id)]
    assert db.get(Skill, skill.id).last_used_at is None
    assert task(gid, **kw) == "succeeded"
    db.expire_all()
    assert db.get(Skill, skill.id).last_used_at is not None


# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("call", ["list", "save", "delete", "ids"])
def test_a_supplied_blank_skill_is_invalid_argument(db, call):
    user = make_user(db)
    caller = type("C", (), {"user_id": user.id})()
    run = {
        "list": lambda: skill_ops.run_list(caller, "   "),
        "save": lambda: skill_ops.run_save(caller, " \t", {"name": "New"}),
        "delete": lambda: skill_ops.run_delete(caller, " "),
        "ids": lambda: skill_ops.skill_ids(db, user.id, "  ", skill_ops.TEXT_KINDS),
    }[call]

    with pytest.raises(McpFailure) as raised:
        run()

    assert raised.value.code == "invalid_argument"
    db.expire_all()
    assert db.query(Skill).filter(Skill.user_id == user.id, Skill.name == "New").count() == 0


@pytest.mark.parametrize("tool,arguments", [
    ("list_skills", {"skill": " "}),
    ("save_skill", {"skill": "  ", "name": "x"}),
    ("generate_image", {"prompt": "a lime", "skill": "\t"}),
])
def test_an_mcp_tool_refuses_a_blank_skill_before_it_runs(tool, arguments):
    from fastmcp.exceptions import ValidationError as McpValidationError

    from app.mcp.registry import TOOL_MANIFEST

    if tool not in TOOL_MANIFEST:
        pytest.skip(f"{tool} is not served on this stack")
    with pytest.raises(McpValidationError) as raised:
        validate_tool_arguments(tool, arguments)

    assert json.loads(str(raised.value))["code"] == "invalid_argument"


@pytest.mark.parametrize("method,path,body", [
    ("GET", "/api/v1/skills/%20%20", None),
    ("PATCH", "/api/v1/skills/%20", {"name": "x", "description": "d", "instructions": "i"}),
    ("DELETE", "/api/v1/skills/%20", None),
    ("POST", "/api/v1/images/quote", {"prompt": "a lime", "skill": "  "}),
])
async def test_rest_refuses_a_blank_skill_as_invalid_argument(fastapi_app, db, fake_redis, method, path, body):
    user = make_user(db)
    _, key = api_keys.create_key(db, user, name="script", scopes=[])
    before = db.query(Skill).filter(Skill.user_id == user.id).count()

    answer = await _call(fastapi_app, method, path, key, body)

    assert answer.json()["code"] == "invalid_argument", answer.text
    db.expire_all()
    assert db.query(Skill).filter(Skill.user_id == user.id).count() == before


