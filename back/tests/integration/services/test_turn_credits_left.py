"""The credits a chat turn's agent is told it has (``TURN_CREDITS_LEFT_KEY``; three ~480-credit video
plans to a user with 15, never told none could start)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agents.graph.agent_v2.prompt import credits_block
from app.agents.shared.constants import TURN_CREDITS_LEFT_KEY
from app.plans import turn_total
from app.services.sessions.chat import _credits_left
from tests.factories import make_user
from tests.factories.credits import make_credit_purchase

pytestmark = pytest.mark.integration

_PLAIN = SimpleNamespace(intent=None, image_defaults=None)
_SESSION = SimpleNamespace(state={"models": {"slug": "sonnet"}})


def test_nothing_is_said_where_nothing_limits_the_user(db, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "plan_enforcement_enabled", False)
    user = make_user(db)
    db.commit()
    assert _credits_left(db, user, _SESSION, _PLAIN, {}) is None
    assert credits_block({TURN_CREDITS_LEFT_KEY: None}) == "" and credits_block({}) == ""


