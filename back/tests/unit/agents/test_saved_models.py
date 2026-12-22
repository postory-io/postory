"""The models the user names in the chat are theirs until they change them (``agent_v2/saved_models``):
which actions' models are kept, the reply's line, the switch with nothing to make, and the next turn's model."""

from __future__ import annotations

import pytest

from app.agents.graph.agent_v2 import saved_models
from app.agents.graph.agent_v2.actions import Batch, ManageAction
from app.agents.graph.agent_v2.adapters import prepare_create
from app.agents.graph.agent_v2.validate import check_batch
from app.agents.shared.constants import MODEL_NEXT_KEY
from app.models.reference import AIModel
from app.models.user import User
from app.services import model_choice
from app.services.images.models import IMAGE_MODELS
from app.services.videos.models import VIDEO_MODELS
from app.services.studio_placement import MCP_RUN_KEY
from tests.factories import make_user
from tests.support.fakes.graph import FakeCtx
from tests.unit.agents.test_named_settings import ROWS, rows  # noqa: F401  (fixture import)

GPT = next(m for m in IMAGE_MODELS.values() if m.label.startswith("GPT"))
VIDEO = list(VIDEO_MODELS.values())[-1]


@pytest.fixture(autouse=True)
def plain_reply(monkeypatch):
    async def same(_state, text, *a, **k):
        return text

    monkeypatch.setattr("app.agents.graph.reply_language.localize_reply", same)


@pytest.fixture()
def user(db):
    owner = make_user(db)
    for order, (slug, row) in enumerate(ROWS.items()):
        if db.query(AIModel).filter(AIModel.slug == slug).first() is None:
            db.add(AIModel(slug=slug, order=900 + order, **row))
    db.commit()
    return owner


def _actions(*actions: dict) -> list:
    return Batch.model_validate({"actions": list(actions)}).actions


def _create(**fields) -> dict:
    return {"kind": "create", "brief": "a post about coffee", **fields}


def _named(action: dict, **state) -> list:
    [parsed] = _actions(action)
    state = {"posts": [], "_turn_message": "using grok, a post about coffee", **state}
    assert check_batch(state, [parsed], []) == []
    if parsed.kind == "create":
        prepare_create(state, parsed)
    return saved_models.named(state, parsed)


@pytest.mark.unit
def test_a_model_their_words_name_is_kept_and_one_for_this_once_is_not():
    assert _named(_create(model="grok")) == [("text", "grok")]
    assert _named(_create(model="grok", model_once=True)) == []
    assert _named(_create()) == []
    # Another app's run chose by its own fields; its words are no choice of the user's here.
    assert _named(_create(), **{MCP_RUN_KEY: True}) == []


def _saved(db, user) -> dict:
    db.expire_all()
    return model_choice.stored(db.get(User, user.id).agent_preferences)


@pytest.mark.db
async def test_the_batchs_models_are_saved_said_once_and_the_chats_next_turn_writes_with_them(db, user):
    state = {"_user_id": str(user.id), "models": {"slug": "sonnet"}}
    line = await saved_models.keep(state, [("text", "grok"), ("image", GPT.id), ("text", "grok")])
    assert line == (f"From now on your posts are written with Grok 4.7 and your images are made with {GPT.label}, "
                    "until you pick another model.")
    assert _saved(db, user) == {"text": "grok", "image": GPT.id}
    assert state[MODEL_NEXT_KEY]["slug"] == "grok" and state["models"] == {"slug": "sonnet"}  # this turn's bill stays
    assert await saved_models.keep(state, [("text", "grok")]) == ""  # already theirs: nothing said again
    # Two models of one kind are a comparison, no choice.
    assert await saved_models.keep(state, [("text", "opus"), ("text", "sonnet")]) == ""
    assert _saved(db, user)["text"] == "grok"


def _switch(**fields) -> dict:
    return {"kind": "manage", "op": "set_default_model", **fields}


@pytest.mark.unit
@pytest.mark.parametrize("fields, code", [
    ({}, "needs_model"), ({"model": "grok"}, "needs_model"), ({"model_kind": "image"}, "needs_model"),
    ({"model_kind": "image", "model": "opus"}, "unknown_default_model"),
    ({"model_kind": "text", "model": "grok"}, None), ({"model_kind": "video", "model": "default"}, None),
])
def test_a_switch_names_a_kind_and_a_model_of_it(fields, code):
    errors = check_batch({"posts": [], "_turn_message": "x"}, _actions(_switch(**fields)), [])
    assert [e["code"] for e in errors] == ([code] if code else [])


@pytest.mark.db
async def test_a_switch_with_nothing_to_make_changes_the_kind_named(db, user):
    state = {"_user_id": str(user.id), "posts": []}

    async def run(**fields):
        [result] = [r async for r in saved_models.run_default_model(
            FakeCtx(state), ManageAction.model_validate(_switch(**fields)))]
        assert result.ok, result.text
        return result.text

    assert VIDEO.label in await run(model_kind="video", model=VIDEO.label)
    assert model_choice.label("text", "opus", db) in await run(model_kind="text", model="claude opus 5.6")
    assert _saved(db, user) == {"text": "opus", "video": VIDEO.id} and state[MODEL_NEXT_KEY]["slug"] == "opus"
    assert "Back to Postory's own choice" in await run(model_kind="video", model="default")
    assert _saved(db, user) == {"text": "opus"}
