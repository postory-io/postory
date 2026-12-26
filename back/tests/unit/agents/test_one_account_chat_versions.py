"""A post's targeted version survives a whole-post edit and a redo
in a chat that holds one account.

An X-only chat wrote a post "for X and Threads": X takes its text, Threads a targeted
version (``per_connection_settings[id].target``). "Make it shorter" left the Threads
version stale (``edit_versions`` returned early in a one-account chat), and Recreate gave
a post on X alone (``destination_account.kept_account`` read ``social_connection_id``
only). Both now read the post's own accounts. No test calls a model.
"""

from __future__ import annotations

import pytest

from app.agents.graph.pipeline import destination_account
from app.agents.graph.pipeline.destination_account import (
    apply_destination_account,
    destination_notes,
    keep_own_accounts,
    own_pick,
    resolve_destination_account,
    version_accounts,
)
from app.agents.graph.pipeline.edit_versions import refresh_edited_versions
from app.agents.graph.pipeline.network_edit import VERSIONS_KEPT_KEY
from app.agents.graph.pipeline.post_accounts import post_accounts
from app.agents.graph.pipeline.schemas import WriterOutput
from app.agents.graph.pipeline.versions import chat_accounts
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.agents.tools.post_limits import TURN_DESTINATION_KEY, content_platform_for_turn, resolve_char_limit
from app.services.sessions.accounts import CONTEXTS_KEY, NETWORK_VERSIONS_KEY
from tests.support.fakes.graph import FakeCtx

X1, TH = "x-1", "threads-9"
THREADS_CONTEXT = {"platform": "threads", "username": "me_th", "text_limit": 500, "thread_state": "available"}


def _post(**extra) -> dict:
    return {"id": "p1", "post": "Our bakery bakes sourdough every Friday.", "parts": None, "is_thread": False,
            "social_connection_id": X1,
            "per_connection_settings": {TH: {"target": True, "parts_override": ["The old Threads take on it."]}}, **extra}


def _state(*chat_extra: str, post: dict | None = None) -> dict:
    """A chat on X (and ``chat_extra``); the user's Threads account is connected."""
    return {
        "social_connection_id": X1, "social_connection_platform": "x",
        "_social_connection_data": {"verified_type": None, "username": "me"},
        "social_connection_ids": [X1, *chat_extra],
        CONTEXTS_KEY: {TH: THREADS_CONTEXT} if TH in chat_extra else {},
        CONNECTED_ACCOUNTS_KEY: [{"id": X1, "platform": "x", "username": "me"},
                                 {"id": TH, "platform": "threads", "username": "me_th"}],
        "posts": [post or _post()],
    }


@pytest.fixture(autouse=True)
def threads_context(monkeypatch):
    monkeypatch.setattr(destination_account, "_load_context", lambda state, account_id: dict(THREADS_CONTEXT))


class Writer:
    def __init__(self):
        self.platforms: list[str] = []

    async def __call__(self, brief, run_id, target):
        self.platforms.append(target.profile.platform)
        return WriterOutput(text=f"Short {target.profile.platform} take.")


async def _no_style(account_id, context, query):
    return ""


# --- a whole-post edit re-adapts the post's own Threads version ----------------------------


async def test_a_whole_post_edit_in_an_x_only_chat_refreshes_the_threads_version():
    state = _state()
    state["_pending_update:p1"] = {"post_id": "p1", "content": "Sourdough every Friday.", "parts": None}
    writer = Writer()

    await refresh_edited_versions(FakeCtx(state=state), write=writer, style=_no_style)

    assert writer.platforms == ["threads"]
    staged = state["_pending_update:p1"]
    assert staged["content"] == "Sourdough every Friday."  # X keeps the edited shared text
    assert staged["per_connection_settings"] == {TH: {"target": True, "parts_override": ["Short threads take."]}}
    assert state[NETWORK_VERSIONS_KEY] == 1


async def test_a_network_scoped_edit_is_still_never_re_adapted():
    state = _state()
    state["_pending_update:p1"] = {"post_id": "p1", "content": _post()["post"], VERSIONS_KEPT_KEY: True,
                                   "per_connection_settings": {TH: {"target": True, "parts_override": ["Mine."]}}}

    async def never(*_a, **_k):
        raise AssertionError("no writer")

    assert await refresh_edited_versions(FakeCtx(state=state), write=never, style=_no_style) == []
    assert state["_pending_update:p1"]["per_connection_settings"][TH]["parts_override"] == ["Mine."]


async def test_a_one_account_post_in_a_one_account_chat_writes_nothing():
    state = _state(post=_post(per_connection_settings={}))
    state["_pending_update:p1"] = {"post_id": "p1", "content": "Edited.", "parts": None}

    async def never(*_a, **_k):
        raise AssertionError("no writer")

    assert await refresh_edited_versions(FakeCtx(state=state), write=never, style=_no_style) == []
    assert "per_connection_settings" not in state["_pending_update:p1"]


def test_a_post_put_on_another_chat_account_alone_gets_no_other_account():
    """X + Threads chat, a post written "for Threads" sits on Threads alone: an edit never adds X."""
    state = _state(TH, post=_post(social_connection_id=TH, per_connection_settings={}))
    assert [a[0] for a in post_accounts(state, state["posts"][0])] == [TH]
    state = _state(TH)  # the chat's main account's post: every chat account, as before
    assert [a[0] for a in post_accounts(state, state["posts"][0])] == [X1, TH]


# --- a redo or Recreate naming no network keeps the post's accounts -----------------------


def test_recreate_in_an_x_only_chat_keeps_the_threads_version():
    state = _state()

    pick = resolve_destination_account(state, ["p1"])

    assert pick["id"] == X1 and pick["platform"] == "x" and pick["kept"] and pick["status"] == "main"
    assert [(p["id"], p["platform"]) for p in pick["also"]] == [(TH, "threads")]
    assert state[TURN_DESTINATION_KEY] == "x"  # written for X, as before
    assert resolve_char_limit(state, None, content_platform_for_turn(state))[0] == 280  # free X's cap holds
    assert [(a[0], a[1]) for a in version_accounts(state, chat_accounts(state))] == [(X1, "x"), (TH, "threads")]
    state["_pending_post:n1"] = {"id": "n1", "post": "new"}
    apply_destination_account(state, "n1")
    assert not state["_pending_post:n1"].get("social_connection_id")  # the chat's main account: no mark
    assert destination_notes(state, 1) == []  # nothing moved, nothing to say


def test_the_board_recreate_with_no_post_selected_keeps_them_too():
    from app.agents.graph.pipeline.planner import _board_recreate_plan
    from app.agents.graph.pipeline.schemas import PostPlan

    state = _state()
    norm = _board_recreate_plan(state, PostPlan(brief="Recreate", archive_first="all"))

    assert len(norm.board_recreate) == 1
    pick = state[destination_account.TURN_DESTINATION_ACCOUNT_KEY]
    assert pick["id"] == X1 and [p["id"] for p in pick["also"]] == [TH] and pick["kept"]


def test_a_threads_led_post_with_an_x_version_stays_threads_led():
    state = _state(post=_post(social_connection_id=TH, per_connection_settings={X1: {"target": True}}))
    pick = resolve_destination_account(state, ["p1"])
    assert (pick["id"], pick["platform"], pick["status"]) == (TH, "threads", "picked")
    assert [p["id"] for p in pick["also"]] == [X1]
    assert resolve_char_limit(state, None, content_platform_for_turn(state))[0] == 500  # Threads' cap
    assert state[TURN_DESTINATION_KEY] == "threads"


def test_a_redo_naming_threads_still_lands_on_threads_alone():
    state = _state()
    state[TURN_DESTINATION_KEY] = "threads"  # "Redo it for Threads only"
    pick = resolve_destination_account(state, ["p1"])
    assert pick["id"] == TH and pick["platform"] == "threads" and not pick.get("also")
    assert len(version_accounts(state, chat_accounts(state))) < 2  # one account: no versions


def test_a_two_account_chats_post_on_both_follows_the_chat_as_before():
    state = _state(TH)
    assert resolve_destination_account(state, ["p1"]) is None


def test_posts_redone_together_on_different_accounts_each_keep_their_own():
    """Each post keeps the version of its own account, not the chat's."""
    state = _state()
    state["posts"].append({"id": "p2", "post": "b", "social_connection_id": X1, "per_connection_settings": {}})
    assert resolve_destination_account(state, ["p1", "p2"]) is None
    keep_own_accounts(state, state["posts"])
    assert [[p["id"], *(a["id"] for a in p["also"])] for p in (own_pick(state, 0), own_pick(state, 1))] == [[X1, TH], [X1]]
