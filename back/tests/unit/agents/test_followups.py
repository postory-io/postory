"""A post's own account caps it (2), the account a post is written
for gives its instructions, two network edits of one post both apply (4), a redo with
fewer new posts keeps the cards on the calendar and a restore takes its own slot (5), a
save naming a network lands on that account, asks which one, or says to connect one (W1).

No test calls a model: the writer answers from ``responses``.
"""

from __future__ import annotations

import pytest

from app.agents.graph.pipeline.edit_op_conflicts import _split_conflicting_ops, run_in_post_order
from app.agents.graph.pipeline.edit_versions import refresh_edited_versions
from app.agents.graph.pipeline.edits import _run_edit_op
from app.agents.graph.pipeline.regeneration import kept_entry_notes, settle_regeneration
from app.agents.graph.pipeline.schemas import EditOperation
from app.agents.graph.pipeline.versions import Profile, Target, account_instructions, version_brief
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.agents.shared.preference_helpers import build_writer_preferences_display
from app.agents.tools.post_core_manage import restore_last_archived_core
from app.agents.tools.post_order import SLOT_BEFORE_KEY, SLOT_INDEX_KEY
from app.agents.tools.post_limits import (
    TURN_DESTINATION_ACCOUNT_KEY, TURN_DESTINATION_KEY, content_platform_for_turn, resolve_char_limit,
    writing_state,
)
from app.agents.tools.thread_limits import thread_part_cap
from app.services.sessions.accounts import CONTEXTS_KEY
from app.services.sessions.post_updates import merge_post_update
from tests.factories.adk_sessions import make_session_post
from tests.support.fakes.graph import FakeCtx
from tests.test_graph_edit_polish import WRITER_SLUG, _pinned_model_config  # noqa: F401  (autouse fixture)
from tests.unit.agents.test_saved_entry_and_network_edit import (
    BS, CONTEXTS, LATER, LI, OWN, SHARED, TH, _chat, _never, _no_style,
)

X1, THREADS_ONLY = "x-1", "threads-9"


def _x_chat(post: dict, **extra) -> dict:
    """A chat on one free X account; the user has a Threads account it does not hold."""
    return {
        "mode": {"name": "Auto", "slug": "auto"},
        "social_connection_id": X1, "social_connection_platform": "x",
        "_social_connection_data": {"verified_type": None},
        "social_connection_ids": [X1],
        CONNECTED_ACCOUNTS_KEY: [{"id": X1, "platform": "x", "username": "me"},
                                 {"id": THREADS_ONLY, "platform": "threads", "username": "me_th"}],
        "posts": [post], **extra,
    }


# ---------------------------------------------------------------------------
# 2 — a post on another account is capped by that account, not the chat's X
# ---------------------------------------------------------------------------


def test_a_threads_post_in_an_x_chat_is_held_to_threads_500_not_x_280():
    post = make_session_post(id="p1", post="t" * 300, social_connection_id=THREADS_ONLY)
    state = _x_chat(post)

    platform = content_platform_for_turn(state, post)
    assert platform == "threads"
    assert resolve_char_limit(state, None, platform, post)[0] == 500
    # The chat's own post is still X's 280.
    own = make_session_post(id="p2", post="x", social_connection_id=X1)
    assert resolve_char_limit(state, None, content_platform_for_turn(state, own), own)[0] == 280


def test_a_threads_thread_in_an_x_chat_is_capped_per_part_by_threads():
    post = make_session_post(id="p1", post="a", parts=["a", "b"], social_connection_id=THREADS_ONLY)
    assert thread_part_cap(_x_chat(post, selected_post_id="p1"), "p1") == (500, "threads")


@pytest.mark.asyncio
async def test_editing_a_threads_post_in_an_x_chat_keeps_a_400_character_result():
    longer = "Sourdough Fridays at our bakery, " * 12  # ~400 characters
    post = make_session_post(id="p1", post="Sourdough Fridays.", social_connection_id=THREADS_ONLY,
                             model=WRITER_SLUG)
    ctx = FakeCtx(_x_chat(post), responses=[f'{{"text": "{longer.strip()}", "parts": null}}'])

    result = await _run_edit_op(ctx, EditOperation(post_id="p1", op="rewrite", instruction="make it longer"), 0)

    assert result["success"], result
    assert "Threads platform limit (500" in ctx.run_calls[0]["node_input"]
    assert ctx.state["_pending_update:p1"]["content"] == longer.strip()


# ---------------------------------------------------------------------------
# the account a post is written for gives its instructions
# ---------------------------------------------------------------------------


def _prefs_state(pick: dict | None) -> dict:
    state = {
        "social_connection_id": X1, "social_connection_platform": "x",
        "_social_connection_data": {"writer_instructions": "End every post with BANANA."},
        "_agent_preferences": {"writer_preferences": {"enabled": True, "content": "Start with KIWI."}},
    }
    if pick is not None:
        state[TURN_DESTINATION_KEY] = "threads"
        state[TURN_DESTINATION_ACCOUNT_KEY] = pick
    return state


def test_the_chats_own_account_keeps_its_instructions():
    prefs = build_writer_preferences_display(writing_state(_prefs_state(None)))
    # Its own after the global ones, which still hold (stage 2).
    assert "KIWI" in prefs and "BANANA" in prefs and prefs.index("KIWI") < prefs.index("BANANA")


def test_a_post_for_another_account_with_none_of_its_own_gets_the_global_ones():
    pick = {"status": "picked", "id": THREADS_ONLY, "platform": "threads", "username": "me_th",
            "context": {"writer_instructions": None}}
    prefs = build_writer_preferences_display(writing_state(_prefs_state(pick)))
    assert "KIWI" in prefs and "BANANA" not in prefs


def test_a_post_for_another_account_gets_its_own_instructions():
    pick = {"status": "picked", "id": THREADS_ONLY, "platform": "threads",
            "context": {"writer_instructions": "Threads: ask a question."}}
    prefs = build_writer_preferences_display(writing_state(_prefs_state(pick)))
    assert "ask a question" in prefs and "BANANA" not in prefs


def test_a_post_on_no_account_gets_only_the_global_ones():
    pick = {"status": "several", "id": None, "platform": "threads", "handles": ["a", "b"]}
    view = writing_state(_prefs_state(pick))
    prefs = build_writer_preferences_display(view)
    assert "KIWI" in prefs and "BANANA" not in prefs
    assert view.get("social_connection_id") is None and view.get("_agent_preferences")


def test_a_version_brief_carries_that_accounts_instructions():
    target = Target(Profile("linkedin", 3000), [LI], "li", CONTEXTS[LI], False, [SHARED])
    brief = version_brief(target, "x", "", "## Creator's Custom Instructions\nLinkedIn: no hashtags.")
    assert "LinkedIn: no hashtags." in brief
    assert "Custom Instructions" not in version_brief(target, "x", "")


def test_each_version_reads_its_own_accounts_instructions_never_the_mains():
    read = account_instructions(_prefs_state(None))
    assert "KIWI" in read(LI, {"platform": "linkedin", "writer_instructions": None})
    assert "BANANA" not in read(LI, {"platform": "linkedin", "writer_instructions": None})
    own = read(TH, {"platform": "threads", "writer_instructions": "Threads: ask a question."})
    assert "ask a question" in own and "BANANA" not in own


# ---------------------------------------------------------------------------
# 4 — "the LinkedIn version longer and the Threads one shorter": both apply
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_two_network_edits_of_one_post_both_apply_each_to_its_own_version():
    longer = "A longer LinkedIn take on our Friday sourdough and the team behind it."
    ctx = FakeCtx(_chat(), responses=[f'{{"text": "{longer}", "parts": null}}',
                                      '{"text": "Sourdough Fridays.", "parts": null}'])
    ops = [EditOperation(post_id="p1", op="rewrite", instruction="LinkedIn longer", network="linkedin"),
           EditOperation(post_id="p1", op="polish", instruction="Threads shorter", network="threads")]

    runnable, rejected = _split_conflicting_ops(ops)
    assert not rejected and len(runnable) == 2
    results = await run_in_post_order(runnable, lambda i, op: _run_edit_op(ctx, op, i))

    assert [r["success"] for r in results] == [True, True]
    assert await refresh_edited_versions(ctx, write=_never, style=_no_style) == []
    merged = merge_post_update(ctx.state["posts"][0], ctx.state["_pending_update:p1"], LATER)
    settings = merged["per_connection_settings"]
    assert merged["post"] == SHARED
    assert settings[LI]["parts_override"] == [longer]
    assert settings[TH]["parts_override"] == ["Sourdough Fridays."]
    assert settings[BS] == OWN[BS]


@pytest.mark.asyncio
async def test_a_main_network_edit_and_a_version_edit_of_one_post_both_apply():
    """Plan S4 D3: an X edit is X's own version beside Threads'; the shared text stays."""
    ctx = FakeCtx(_chat(), responses=['{"text": "Threads: shorter.", "parts": null}',
                                      '{"text": "X: sourdough Fridays.", "parts": null}'])
    ops = [EditOperation(post_id="p1", op="polish", instruction="Threads shorter", network="threads"),
           EditOperation(post_id="p1", op="polish", instruction="X shorter", network="twitter")]
    runnable, rejected = _split_conflicting_ops(ops)
    assert not rejected
    results = await run_in_post_order(runnable, lambda i, op: _run_edit_op(ctx, op, i))

    assert [r["success"] for r in results] == [True, True]
    merged = merge_post_update(ctx.state["posts"][0], ctx.state["_pending_update:p1"], LATER)
    settings = merged["per_connection_settings"]
    assert merged["post"] == SHARED
    assert settings[X1] == {"parts_override": ["X: sourdough Fridays."]}
    assert set(merged["own_versions"]) == {X1, TH}
    assert settings[TH]["parts_override"] == ["Threads: shorter."]
    assert settings[BS] == OWN[BS] and settings[LI] == OWN[LI]


def test_two_whole_post_edits_or_one_network_twice_still_collide():
    whole = [EditOperation(post_id="p1", op="polish", instruction="a"),
             EditOperation(post_id="p1", op="rewrite", instruction="b")]
    assert len(_split_conflicting_ops(whole)[1]) == 1
    twice = [EditOperation(post_id="p1", op="polish", instruction="a", network="linkedin"),
             EditOperation(post_id="p1", op="rewrite", instruction="b", network="linkedin")]
    assert len(_split_conflicting_ops(twice)[1]) == 1
    # The shared text and one version are two texts: both run, the shared one first.
    both = [EditOperation(post_id="p1", op="replace", instruction="b", network="linkedin"),
            EditOperation(post_id="p1", op="polish", instruction="a")]
    assert not _split_conflicting_ops(both)[1]


# ---------------------------------------------------------------------------
# 5 — fewer new posts than old: the cards on the calendar stay; restore's own slot
# ---------------------------------------------------------------------------


def test_a_redo_with_fewer_new_posts_keeps_the_unreplaced_calendar_cards():
    p0 = make_session_post(id="p0", post="old 1", saved_draft_id="d0", placed_at=LATER)
    p1 = make_session_post(id="p1", post="old 2", saved_draft_id="d1", placed_at=LATER)
    p2 = make_session_post(id="p2", post="old 3")
    state = {"posts": [p0, p1, p2], "_turn_archived_count": 0,
             "_pending_post:new0": make_session_post(id="new0", post="one new")}

    assert settle_regeneration(state, ["p0", "p1", "p2"], [{"success": True, "post_id": "new0"}], 1) is False

    assert state["_pending_post:new0"]["saved_draft_id"] == "d0"
    assert {p["id"] for p in state["archived_posts"]} == {"p0", "p2"}
    assert [p["id"] for p in state["posts"]] == ["p1"]
    note = " ".join(kept_entry_notes(state))
    assert "stays as it was" in note and "calendar" in note


def test_a_redo_that_replaces_every_card_keeps_none_and_says_nothing():
    p0 = make_session_post(id="p0", post="old", saved_draft_id="d0")
    state = {"posts": [p0], "_turn_archived_count": 0, "_pending_post:new0": make_session_post(id="new0")}
    settle_regeneration(state, ["p0"], [{"success": True, "post_id": "new0"}], 1)
    assert kept_entry_notes(state) == []
    # A later turn with no redo says nothing either.
    state["_turn_kept_entries"] = ["p9"]
    settle_regeneration(state, [], [], 0)
    assert kept_entry_notes(state) == []


def test_a_restored_card_goes_back_to_its_own_slot_before_its_replacement():
    a, b, c = (make_session_post(id=i, post=i) for i in ("A", "B", "C"))
    state = {"posts": [a, b, c], "_turn_archived_count": 0, "_pending_post:B2": make_session_post(id="B2")}

    settle_regeneration(state, ["B"], [{"success": True, "post_id": "B2"}], 1)
    replacement = state.pop("_pending_post:B2")
    state["posts"].insert(1, {k: v for k, v in replacement.items() if k not in (SLOT_BEFORE_KEY, SLOT_INDEX_KEY)})
    assert [p["id"] for p in state["posts"]] == ["A", "B2", "C"]

    assert restore_last_archived_core(state)["success"]
    assert [p["id"] for p in state["posts"]] == ["A", "B", "B2", "C"]


# ---------------------------------------------------------------------------
# W1 — "save this as a draft for my Bluesky account" lands on that account
# ---------------------------------------------------------------------------


def _save_state(message: str, *, accounts: list[dict], main: dict | None = None) -> dict:
    state = {"_turn_message": message, CONNECTED_ACCOUNTS_KEY: accounts,
             "posts": [make_session_post(id="p1", post="Our sourdough Fridays.")]}
    if main:
        state.update(social_connection_id=main["id"], social_connection_platform=main["platform"],
                     social_connection_username=main["username"], social_connection_ids=[main["id"]])
    return state


@pytest.fixture
def saved(monkeypatch):
    calls = []

    async def fake_save(state, post_id=None, content=None, connection_id=None):
        calls.append({"post_id": post_id, "connection_id": connection_id})
        return {"success": True, "message": "Saved to drafts!"}
    monkeypatch.setattr("app.agents.tools.post_core_manage.save_to_drafts_core", fake_save)
    return calls


BLUESKY = {"id": "bs-9", "platform": "bluesky", "username": "me.bsky.social"}


def _save_op(network="bluesky", quote="for my Bluesky account"):
    from app.agents.graph.pipeline.manage_schemas import ManageOperation

    return ManageOperation(action="save_to_drafts", post_id="p1", network=network, network_quote=quote)


@pytest.mark.asyncio
async def test_a_follow_up_save_for_a_named_account_lands_there_and_says_so(saved):
    from app.agents.graph.pipeline.op_accounts import save_on_named_account

    state = _save_state("save this as a draft for my Bluesky account", accounts=[BLUESKY])
    result = await save_on_named_account(state, _save_op())

    assert saved == [{"post_id": "p1", "connection_id": "bs-9"}]
    assert result["note"] == "It is on your Bluesky account @me.bsky.social."


@pytest.mark.asyncio
async def test_a_save_for_threads_in_an_x_chat_goes_to_threads(saved):
    from app.agents.graph.pipeline.op_accounts import save_on_named_account

    state = _save_state("save it as a draft for Threads",
                        accounts=[{"id": X1, "platform": "x", "username": "me"},
                                  {"id": THREADS_ONLY, "platform": "threads", "username": "me_th"}],
                        main={"id": X1, "platform": "x", "username": "me"})
    result = await save_on_named_account(state, _save_op("threads", "for Threads"))
    assert saved[0]["connection_id"] == THREADS_ONLY and "Threads account @me_th" in result["note"]


@pytest.mark.asyncio
async def test_several_or_no_account_on_the_network_saves_nothing_and_says_which(saved):
    from app.agents.graph.pipeline.op_accounts import save_on_named_account

    two = [BLUESKY, {"id": "bs-8", "platform": "bluesky", "username": "work.bsky.social"}]
    several = await save_on_named_account(_save_state("save it for my Bluesky account", accounts=two),
                                          _save_op(quote="for my Bluesky account"))
    none = await save_on_named_account(_save_state("save it for my Bluesky account", accounts=[]),
                                       _save_op(quote="for my Bluesky account"))
    assert saved == []
    assert not several["success"] and "which one" in several["error"] and "@work.bsky.social" in several["error"]
    assert not none["success"] and "Channels" in none["error"]


@pytest.mark.asyncio
async def test_a_network_not_named_this_turn_changes_nothing(saved):
    from app.agents.graph.pipeline.op_accounts import save_on_named_account

    state = _save_state("save it to drafts", accounts=[BLUESKY])
    result = await save_on_named_account(state, _save_op(quote="for my Bluesky account"))
    assert saved == [{"post_id": "p1", "connection_id": None}] and "note" not in result


@pytest.mark.asyncio
async def test_save_to_drafts_core_puts_the_card_on_the_named_account_alone(monkeypatch):
    from app.agents.tools import post_core_manage

    seen = {}

    class _Saved:
        class post:
            id = "draft-1"

    def fake_save_session_post(db, user, state, session_post, **_kw):
        seen.update(session_post)
        return _Saved

    monkeypatch.setattr("app.services.studio_drafts.save_session_post", fake_save_session_post)
    monkeypatch.setattr("app.database.SessionLocal", lambda: type("DB", (), {
        "get": lambda self, *_a: object(), "close": lambda self: None})())
    post = make_session_post(id="p1", post="text", per_connection_settings={X1: {"target": True}})
    state = {"_user_id": "00000000-0000-0000-0000-000000000001", "posts": [post]}

    result = await post_core_manage.save_to_drafts_core(state, post_id="p1", connection_id="bs-9")

    assert result["success"], result
    assert seen["social_connection_id"] == "bs-9" and seen["per_connection_settings"] == {}
    assert state["posts"][0]["social_connection_id"] == "bs-9"
