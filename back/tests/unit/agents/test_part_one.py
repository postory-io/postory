""""make it one post for LinkedIn" on a shared thread — the network's version edit gives the writer
every part (joined) and says it is one post there; with its own version it edits that. No test calls a model."""

from __future__ import annotations

from types import SimpleNamespace

from app.agents.graph.pipeline.network_edit import NetworkScope, network_scope, scope_brief_note
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.services.sessions.accounts import CONTEXTS_KEY

X1, LI = "x-1", "li-1"
THREAD = ["Part one.", "Part two.", "Part three."]


def _state(settings: dict) -> dict:
    return {
        "social_connection_id": X1, "social_connection_platform": "x", "social_connection_ids": [X1, LI],
        "_social_connection_data": {"verified_type": None, "username": "me"},
        CONTEXTS_KEY: {LI: {"platform": "linkedin", "username": "li", "text_limit": 3000}},
        CONNECTED_ACCOUNTS_KEY: [{"id": X1, "platform": "x", "username": "me"},
                                 {"id": LI, "platform": "linkedin", "username": "li"}],
        "posts": [{"id": "p1", "post": THREAD[0], "parts": THREAD, "is_thread": True,
                   "social_connection_id": X1, "per_connection_settings": settings}],
    }


def test_a_one_part_networks_edit_sees_the_whole_thread_as_one_post():
    state = _state({LI: {"target": True}})
    scope = network_scope(state, state["posts"][0], SimpleNamespace(network="linkedin", op="rewrite"))
    assert isinstance(scope, NetworkScope)
    assert scope.account_ids == [LI] and scope.limit == 3000
    assert scope.parts == ["Part one.\n\nPart two.\n\nPart three."] and scope.joined_from == 3
    note = scope_brief_note(scope)
    assert "all 3 parts of the shared thread" in note and "ONE LinkedIn post" in note


def test_its_own_version_is_what_it_edits():
    state = _state({LI: {"target": True, "parts_override": ["All as one."]}})
    scope = network_scope(state, state["posts"][0], SimpleNamespace(network="linkedin", op="rewrite"))
    assert scope.parts == ["All as one."] and scope.joined_from == 0
    assert "multi-part" not in scope_brief_note(scope)
