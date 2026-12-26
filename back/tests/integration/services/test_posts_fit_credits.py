"""A batch of posts asked past the balance: the agent is told how many fit, those are written, and the
reply says the price of the rest; a picture sent again in the chat is not read and billed again."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agents.generation_turn import TURN_KEY
from app.agents.graph.agent_v2 import apply_tool
from app.agents.graph.agent_v2.actions import Batch
from app.agents.graph.agent_v2.post_credits import over_credits_errors, posts_line
from app.agents.graph.agent_v2.prompt import credits_block
from app.agents.graph.pipeline import photo_notes
from app.agents.shared.constants import TURN_CREDITS_LEFT_KEY
from app.services import turn_credits as tc
from tests.factories import make_user
from tests.factories.credits import make_credit_purchase

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _enforced(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "plan_enforcement_enabled", True)


def _funded(db, credits: float):
    user = make_user(db)
    make_credit_purchase(db, user, credits=credits)
    db.commit()
    return user


def _create(count: int, **fields) -> dict:
    return {"kind": "create", "brief": "a post", "count": count, "angles": [f"idea {i}" for i in range(count)], **fields}


def _actions(*raw: dict) -> list:
    return list(Batch.model_validate({"actions": list(raw)}).actions)


async def test_posts_a_named_model_writes_are_counted_at_its_price(db, monkeypatch):
    """The message stays the chat's, 7; each post is its own writer's: ChatGPT's 6, Luna's 1 (code)."""
    from app.agents.graph.agent_v2 import named_settings

    monkeypatch.setattr(named_settings, "text_models", lambda: {"chatgpt": "ChatGPT", "luna": "Luna"})
    user = _funded(db, 20)
    state = {"_user_id": str(user.id)}
    with tc.metered(user.id):
        [short] = await over_credits_errors(state, _actions(_create(3, model="chatgpt")))
        assert (short["fits"], short["cost"], short["rest"], short["rest_cost"]) == (2, 25, 1, 13)
        assert await over_credits_errors(state, _actions(_create(10, model="luna"))) == []
        [mixed] = await over_credits_errors(state, _actions(_create(5, model="luna"), _create(2, model="chatgpt")))
        assert (mixed["fits"], mixed["cost"], mixed["rest_cost"]) == (6, 24, 13)


async def test_an_apps_request_keeps_its_count_and_an_unlimited_user_theirs(db, monkeypatch):
    from app.config import settings

    user = _funded(db, 20)
    state = {"_user_id": str(user.id), TURN_KEY: {"fields": {"count": 10}}}
    with tc.metered(user.id):
        assert await over_credits_errors(state, _actions(_create(10))) == []
        monkeypatch.setattr(settings, "plan_enforcement_enabled", False)
        assert await over_credits_errors({"_user_id": str(user.id)}, _actions(_create(10))) == []


def _photo(n: int, asset: str | None, **more) -> dict:
    return {"n": n, "id": f"p{n}", "mime": "image/jpeg", "source_asset_id": asset, **more}


def test_a_picture_sent_again_is_already_seen():
    note = {"summary": "A profile", "details": "d", "text": "t", "failed": False}
    state = {"chat_photos": [_photo(1, "a"), _photo(2, "a"), _photo(3, "b"), _photo(4, None), _photo(5, "f"), _photo(6, "f")],
             photo_notes.NOTES_KEY: {"p1": note, "p5": {"failed": True, "tries": 1}}}
    known = photo_notes.notes(state)
    assert known["p2"] == note
    assert not {"p3", "p4", "p6"} & set(known)  # another file, no library file, and one whose read failed
