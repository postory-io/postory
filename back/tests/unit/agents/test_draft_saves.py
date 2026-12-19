"""One post saved as a draft for two named accounts is ONE draft on both.

The manage planner emits one ``save_to_drafts`` op per named account. Each op saved the
same draft, re-pointing it, so it ended on the last account while the reply named both.
The ops of one post are merged before the save (``pipeline/draft_saves.py``).
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.agents.graph.pipeline.draft_saves import MergedSave, merge_draft_saves
from app.agents.graph.pipeline.manage import manage_apply_node
from app.agents.graph.pipeline.manage_schemas import ManageOperation, ManagePlan
from app.agents.shared.turn_quotes import start_turn_request
from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.agents.test_followups import BLUESKY, _save_state

pytestmark = pytest.mark.usefixtures("fake_redis")

X = {"id": "x-1", "platform": "x", "username": "me_on_x"}
THREADS = {"id": "th-1", "platform": "threads", "username": "me.threads"}
THREADS_2 = {"id": "th-2", "platform": "threads", "username": "work.threads"}


def _save(account="", network=None, quote="", post_id="p1", content=""):
    return ManageOperation(action="save_to_drafts", post_id=post_id, content=content, account=account,
                           network=network, network_quote=quote)


@pytest.fixture
def writes(monkeypatch):
    """The session posts the one save path receives (no database)."""
    added: list[dict] = []

    def save(_db, _user, _state, session_post, **_kw):
        added.append(dict(session_post))
        return SimpleNamespace(post=SimpleNamespace(  # the draft on the accounts the save puts it on
            id=uuid.uuid4(), social_connection_id=session_post.get("social_connection_id"),
            per_connection_settings=session_post.get("per_connection_settings")))

    monkeypatch.setattr("app.database.SessionLocal", lambda: SimpleNamespace(
        get=lambda _m, uid: SimpleNamespace(id=uid), close=lambda: None))
    monkeypatch.setattr("app.services.studio_drafts.save_session_post", save)
    return added


async def _apply(state: dict, *ops: ManageOperation) -> dict:
    state["_user_id"] = str(uuid.uuid4())
    return (await manage_apply_node(FakeCtx(state), ManagePlan(operations=list(ops)))).output


def test_saves_of_one_post_merge_others_pass_through():
    a, b, other = _save("x-1"), _save("bs-9"), _save("x-1", post_id="p2")
    archive = ManageOperation(action="archive", post_id="p3")
    merged = merge_draft_saves([a, archive, b, other])
    assert isinstance(merged[0], MergedSave) and merged[0].ops == (a, b) and merged[0].post_id == "p1"
    assert merged[1:] == [archive, other]
    text = [_save(post_id="", content="hi"), _save(post_id="", content="hi")]
    assert merge_draft_saves(text) == text  # a text save makes its own draft
    assert merge_draft_saves([a]) == [a]


async def test_two_named_handles_save_one_draft_on_both(writes):
    state = _save_state("save it as a draft for @me_on_x and @me.bsky.social", accounts=[X, BLUESKY])
    summary = await _apply(state, _save("x-1"), _save("bs-9"))
    (row,) = writes
    assert row["social_connection_id"] == "x-1"
    assert row["per_connection_settings"] == {"bs-9": {"target": True}}
    assert summary["done"] == 1 and summary["failed"] == 0 and summary["kind"] == "save_to_drafts"
    assert summary["note"] == "It is on your X account @me_on_x and your Bluesky account @me.bsky.social."
    (card,) = state["posts"]  # the board card carries both accounts too
    assert card["social_connection_id"] == "x-1" and card["per_connection_settings"]["bs-9"]["target"] is True


async def test_two_named_networks_save_one_draft_on_both(writes):
    state = _save_state("save it to drafts for X and Bluesky", accounts=[X, BLUESKY])
    summary = await _apply(state, _save(network="x", quote="for X"), _save(network="bluesky", quote="Bluesky"))
    (row,) = writes
    assert row["social_connection_id"] == "x-1" and row["per_connection_settings"] == {"bs-9": {"target": True}}
    assert "@me_on_x" in summary["note"] and "@me.bsky.social" in summary["note"]


async def test_one_named_account_still_saves_there_alone(writes):
    state = _save_state("save it to drafts for @me_on_x", accounts=[X, BLUESKY])
    summary = await _apply(state, _save("x-1"))
    (row,) = writes
    assert row["social_connection_id"] == "x-1" and row["per_connection_settings"] == {}
    assert summary["note"] == "It is on your X account @me_on_x."


async def test_a_plain_save_keeps_the_posts_own_accounts(writes):
    state = _save_state("save it to drafts", accounts=[X, BLUESKY])
    state["posts"][0].update(social_connection_id="x-1", per_connection_settings={"bs-9": {"target": True}})
    summary = await _apply(state, _save())
    (row,) = writes
    assert row["social_connection_id"] == "x-1" and row["per_connection_settings"] == {"bs-9": {"target": True}}
    assert summary["done"] == 1 and not summary.get("note")


async def test_a_which_one_question_on_either_saves_nothing(writes):
    state = _save_state("save it as a draft for @me_on_x and Threads", accounts=[X, THREADS, THREADS_2])
    summary = await _apply(state, _save("x-1"), _save(network="threads", quote="Threads"))
    assert writes == [] and summary["done"] == 0 and summary["asks"] and "which one" in summary["asks"][0]


# -- the which-one answer keeps the asked turn's other accounts (minor) -------------------

def _on_x(state: dict) -> dict:
    state["posts"][0].update(social_connection_id="x-1", per_connection_settings={})
    return state


async def test_the_which_threads_answer_keeps_the_x_the_request_named(writes):
    """(minor): "for @me_on_x and Threads" → "which Threads account?" → "the second one"."""
    state = _on_x(_save_state("save it as a draft for @me_on_x and Threads", accounts=[X, THREADS, THREADS_2]))
    summary = await _apply(state, _save("x-1"), _save(network="threads", quote="Threads"))
    assert writes == [] and summary["asks"]
    start_turn_request(state)  # the next turn
    state["_turn_message"] = "the second one"
    summary = await _apply(state, _save("th-2"))
    (row,) = writes
    assert row["social_connection_id"] == "x-1" and row["per_connection_settings"] == {"th-2": {"target": True}}
    assert "@me_on_x" in summary["note"] and "@work.threads" in summary["note"]
    start_turn_request(state)  # one turn only: a later save is not widened
    state["_turn_message"] = "save it for @work.threads"
    for key in ("saved_draft_id", "saved_revision"):  # a fresh save (the fake database reads no draft)
        state["posts"][0].pop(key, None)
    await _apply(state, _save("th-2"))
    assert writes[-1]["social_connection_id"] == "th-2" and writes[-1]["per_connection_settings"] == {}


async def test_one_op_naming_a_network_and_another_networks_handle_saves_on_both(writes):
    """The planner put "X and @work.threads" in one op (network x, account the Threads handle)."""
    state = _on_x(_save_state("X and @work.threads", accounts=[X, THREADS, THREADS_2]))
    summary = await _apply(state, _save("th-2", network="x", quote="X"))
    (row,) = writes
    assert row["social_connection_id"] == "x-1" and row["per_connection_settings"] == {"th-2": {"target": True}}
    assert "@work.threads" in summary["note"] and "@me_on_x" in summary["note"]
