"""A first turn whose dispatch fails gets its skills back before its slot is released:
a retry that takes the slot reads them, no restore lands later."""

from __future__ import annotations

import pytest

from app.agents.shared.turn_skills import CREATE_SKILLS_KEY
from app.services import skills as svc
from tests.factories.adk_sessions import fake_adk, make_session_state  # noqa: F401
from tests.factories.credits import make_credit_purchase
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.factories.skills import make_skills

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _graph_dispatch(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "studio_stub_turn", False)


def test_the_first_turns_skills_are_back_before_the_slot_is_released(
    client, db, fake_adk, user, as_user, fake_redis, monkeypatch,
):
    from app.services.sessions import chat
    from tests.support.turns import record_turns

    make_credit_purchase(db, user)
    svc.list_user_skills(db, user.id)
    (skill,) = make_skills(db, user.id, "hook-first")
    sid = fake_adk.seed(user.id, state={**make_session_state(), CREATE_SKILLS_KEY: [str(skill.id)]})

    def boom(*a, **kw):
        raise RuntimeError("broker down")

    seen_at_release: list = []
    real_clear = chat.clear_task_keys

    def clear(user_id, session_id, task_id):
        seen_at_release.append(fake_adk.raw(user.id, sid).state.get(CREATE_SKILLS_KEY))
        return real_clear(user_id, session_id, task_id)

    record_turns(monkeypatch, enqueue=boom)
    monkeypatch.setattr(chat, "clear_task_keys", clear)

    sent = client.post(f"/api/sessions/{sid}/messages", json={"message": "write a post"}, headers=as_user)
    assert sent.status_code == 500

    assert seen_at_release == [[str(skill.id)]]
