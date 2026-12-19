"""A first read of the skills copies the defaults and COMMITS; every caller
that holds rows or a transaction at that moment still answers right for a user never seeded."""

from __future__ import annotations

import pytest

from app.models.skill import Skill
from app.services.skill_defaults import DEFAULT_SKILLS
from tests.factories import make_bluesky_connection, make_user

pytestmark = pytest.mark.db

SLUGS = [d["slug"] for d in DEFAULT_SKILLS]


def _unseeded(db):
    user = make_user(db)
    assert db.query(Skill).filter(Skill.user_id == user.id).count() == 0
    return user


def test_the_planners_settings_block_reads_its_accounts_past_the_copy(db):
    from app.agents.graph.pipeline.manage_settings import settings_block

    user = _unseeded(db)
    conn = make_bluesky_connection(db, user, platform_username="me.bsky.social")
    conn.writer_instructions = "Always in lowercase."
    db.commit()

    block = settings_block({"_user_id": str(user.id)})

    assert all(f"{slug}:" in block for slug in SLUGS)
    assert "[account bluesky @me.bsky.social]\nAlways in lowercase." in block


def test_a_turns_first_send_seeds_before_it_reads_the_message(db):
    from app.agents.shared.turn_named import SKILL, TURN_NAMED_KEY
    from app.agents.shared.turn_skills import SKILL_CATALOG_KEY
    from app.schemas.session import SendMessageRequest
    from app.services.skill_defaults import internal_catalog
    from app.services.sessions.chat import build_turn_state_delta

    class _Session:
        state: dict = {}

    user = _unseeded(db)

    delta = build_turn_state_delta(db, user, "s1", _Session(), SendMessageRequest(message="Change /viral-post"))

    assert [s["slug"] for s in delta[TURN_NAMED_KEY][SKILL]] == ["viral-post"]
    # Every default that is on and not ``always``, and Postory's internal ones, which have no row.
    assert {c["slug"] for c in delta[SKILL_CATALOG_KEY]} == (
        {d["slug"] for d in DEFAULT_SKILLS if not d["always"]} | {c["slug"] for c in internal_catalog()})
