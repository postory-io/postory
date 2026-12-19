"""Text versions per account, the card's way.

* D3 — "just for @two" gives that account its own version; the shared text and every other
  account stay as they were, the main account's network too.
* ``connection_ids`` — only the user's accounts; one of two on a network stands when its handle
  is in the user's words, else the reply asks which.
* A version that already went out is refused (the card PUT's 409 read), worded from its code.
* ``refresh_edited_versions`` never re-adapts a version this turn set, nor an own version on
  the main account's network; the reply names the accounts that keep their own text.
* ``op="replace"`` stores the user's dictated words as they wrote them, no writer.

No test calls a model: the writer answers from ``responses`` or a canned ``write=``.
"""

from __future__ import annotations

import pytest

from app.agents.graph.pipeline import network_edit
from app.agents.graph.pipeline.edit_op_conflicts import _split_conflicting_ops, run_in_post_order
from app.agents.graph.pipeline.edit_versions import refresh_edited_versions
from app.agents.graph.pipeline.edits import UNQUOTED_TEXT, _run_edit_op
from app.agents.graph.pipeline.edit_planner_recovery import edit_planner_payload
from app.agents.graph.pipeline.network_edit import (
    ACCOUNT_UNKNOWN, NO_VERSION, VERSION_SENT, VERSIONS_SET_KEY, take_added_account_notes,
)
from app.agents.graph.pipeline.schemas import EditOperation, WriterOutput
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.services.sessions.accounts import CONTEXTS_KEY
from app.services.sessions.post_updates import OWN_VERSIONS_KEY, merge_post_update
from tests.support.fakes.graph import FakeCtx
from tests.test_graph_edit_polish import WRITER_SLUG, _pinned_model_config  # noqa: F401  (autouse fixture)
from tests.unit.agents.test_saved_entry_and_network_edit import LATER, _never, _no_style

X1, X2, TH = "x-1", "x-2", "threads-1"
FOREIGN = "9d3c1f0e-2b7a-4e55-8c1d-6f0a2b3c4d5e"  # an account id (a UUID) that is not the user's
SHARED = "Our bakery bakes sourdough every Friday, and the starter is ten years old."
THREADS_TEXT = "Sourdough Fridays at our bakery: a ten-year-old starter and a long queue by nine."
SHORT = "Sourdough Fridays."
CONTEXTS = {
    X2: {"platform": "x", "username": "two"},
    TH: {"platform": "threads", "username": "th", "text_limit": 500, "thread_state": "available"},
}


def _state(message: str = "", x2_own: list[str] | None = None) -> dict:
    """A chat on two X accounts and Threads; its post goes to all three, Threads with its own text."""
    settings = {X2: {"target": True, **({"parts_override": x2_own} if x2_own else {})},
                TH: {"target": True, "parts_override": [THREADS_TEXT]}}
    post = {"id": "p1", "post": SHARED, "parts": None, "model": WRITER_SLUG, "per_connection_settings": settings}
    return {
        "mode": {"name": "Auto", "slug": "auto"},
        "social_connection_id": X1, "social_connection_platform": "x",
        "_social_connection_data": {"verified_type": None, "username": "one"},
        "social_connection_ids": [X1, X2, TH], CONTEXTS_KEY: CONTEXTS,
        CONNECTED_ACCOUNTS_KEY: [{"id": X1, "platform": "x", "username": "one"},
                                 {"id": X2, "platform": "x", "username": "two"},
                                 {"id": TH, "platform": "threads", "username": "th"}],
        "posts": [post], "_turn_message": message,
    }


def _merged(ctx: FakeCtx) -> dict:
    return merge_post_update(ctx.state["posts"][0], ctx.state["_pending_update:p1"], LATER)


# --- D3: an own version for the named account -------------------------------------------------


async def test_just_for_one_x_account_is_its_own_version_and_nothing_else_changes():
    ctx = FakeCtx(_state("write a shorter version just for @two"), responses=[f'{{"text": "{SHORT}", "parts": null}}'])
    op = EditOperation(post_id="p1", op="rewrite", instruction="Shorter", network="x", connection_ids=X2)

    result = await _run_edit_op(ctx, op, 0)

    assert result["success"] and result["kind"] == "updated"
    assert SHARED in ctx.run_calls[0]["node_input"]  # it had none: written from the shared text
    assert await refresh_edited_versions(ctx, write=_never, style=_no_style) == []
    merged = _merged(ctx)
    assert merged["post"] == SHARED  # the shared text byte-identical
    settings = merged["per_connection_settings"]
    assert settings[X2] == {"target": True, "parts_override": [SHORT]} and merged[OWN_VERSIONS_KEY] == [X2]
    assert settings[TH] == {"target": True, "parts_override": [THREADS_TEXT]}
    assert X1 not in settings  # the main X account still goes out with the shared text
    assert ctx.state["_pending_update:p1"][VERSIONS_SET_KEY] == [X2]
    assert take_added_account_notes(ctx.state) == [
        "Only @two (X) got this version — the shared text and your other accounts stay as they were."]


async def test_the_x_version_named_by_network_is_every_x_accounts_own():
    """D7: "a shorter X version" gives every ticked X account that version; Threads stays."""
    ctx = FakeCtx(_state("a shorter X version"), responses=[f'{{"text": "{SHORT}", "parts": null}}'])
    op = EditOperation(post_id="p1", op="rewrite", instruction="Shorter", network="x")

    assert (await _run_edit_op(ctx, op, 0))["success"]
    settings = _merged(ctx)["per_connection_settings"]
    assert settings[X1] == {"parts_override": [SHORT]} and settings[X2]["parts_override"] == [SHORT]
    assert set(_merged(ctx)[OWN_VERSIONS_KEY]) == {X1, X2}
    assert settings[TH]["parts_override"] == [THREADS_TEXT] and _merged(ctx)["post"] == SHARED


async def test_a_post_on_one_account_is_still_edited_in_place():
    state = _state("make it shorter for X")
    state["posts"][0]["per_connection_settings"] = {}
    state["posts"][0]["accounts_set"] = True
    ctx = FakeCtx(state, responses=[f'{{"text": "{SHORT}", "parts": null}}'])
    op = EditOperation(post_id="p1", op="rewrite", instruction="Shorter", network="x")

    assert (await _run_edit_op(ctx, op, 0))["success"]
    assert _merged(ctx)["post"] == SHORT and VERSIONS_SET_KEY not in ctx.state["_pending_update:p1"]


# --- connection_ids: only the user's accounts, and which one ------------------------------------


async def test_an_account_that_is_not_the_users_is_refused_before_any_writer():
    ctx = FakeCtx(_state("just for @stranger"), responses=['{"text": "never", "parts": null}'])
    op = EditOperation(post_id="p1", op="rewrite", instruction="Shorter", network="x", connection_ids=FOREIGN)

    result = await _run_edit_op(ctx, op, 0)

    assert not result["success"] and result["failure_kind"] == ACCOUNT_UNKNOWN
    assert "isn't one of your connected accounts" in result["reason"]
    assert "_pending_update:p1" not in ctx.state and not ctx.run_calls


@pytest.mark.parametrize("raw", ["none — the user named no account", "the shared text, no account named",
                                 "all accounts (shared text)"])
async def test_prose_in_connection_ids_names_no_account_and_edits_the_shared_text(raw):
    """The planner wrote prose in connection_ids for a plain edit; its words are no ids, so the
    op edits the shared text — never refused as "isn't one of your connected accounts"."""
    ctx = FakeCtx(_state("make it shorter"), responses=[f'{{"text": "{SHORT}", "parts": null}}'])
    op = EditOperation(post_id="p1", op="rewrite", instruction="Make this post shorter", connection_ids=raw)
    assert op.account_ids  # the schema keeps the words: the turn's accounts decide

    result = await _run_edit_op(ctx, op, 0)

    assert result["success"] and result["kind"] == "updated"
    assert _merged(ctx)["post"] == SHORT
    assert VERSIONS_SET_KEY not in ctx.state["_pending_update:p1"]


async def test_prose_beside_a_real_handle_id_keeps_that_account():
    """A word beside the user's id is dropped; the id still scopes the op to that account."""
    ctx = FakeCtx(_state("write a shorter version just for @two"), responses=[f'{{"text": "{SHORT}", "parts": null}}'])
    op = EditOperation(post_id="p1", op="rewrite", instruction="Shorter", network="x", connection_ids=f"{X2}, only")

    assert (await _run_edit_op(ctx, op, 0))["success"]
    merged = _merged(ctx)
    assert merged["post"] == SHARED and merged["per_connection_settings"][X2]["parts_override"] == [SHORT]


async def test_one_of_two_x_accounts_the_user_did_not_name_asks_which():
    ctx = FakeCtx(_state("make the second X account's text shorter"), responses=['{"text": "never", "parts": null}'])
    op = EditOperation(post_id="p1", op="rewrite", instruction="Shorter", network="x", connection_ids=X2)

    result = await _run_edit_op(ctx, op, 0)

    assert not result["success"] and result["failure_kind"] == NO_VERSION
    assert result["reason"] == "you have 2 X accounts — say which one this version is for (@one or @two)."
    assert not ctx.run_calls and "_pending_update:p1" not in ctx.state


# --- a version that already went out ------------------------------------------------------------


async def test_a_version_that_went_out_is_refused_with_the_reason(monkeypatch):
    monkeypatch.setattr(network_edit, "sent_account_ids", lambda _s, _p: {X2: "published"})
    ctx = FakeCtx(_state("just for @two"), responses=['{"text": "never", "parts": null}'])
    op = EditOperation(post_id="p1", op="rewrite", instruction="Shorter", network="x", connection_ids=X2)

    result = await _run_edit_op(ctx, op, 0)

    assert not result["success"] and result["failure_kind"] == VERSION_SENT
    assert result["reason"] == "@two (X) already got this post, so its text can't change there."
    assert not ctx.run_calls and "_pending_update:p1" not in ctx.state


async def test_a_network_edit_skips_the_account_that_went_out_and_says_so(monkeypatch):
    monkeypatch.setattr(network_edit, "sent_account_ids", lambda _s, _p: {X1: "publishing"})
    ctx = FakeCtx(_state("a shorter X version"), responses=[f'{{"text": "{SHORT}", "parts": null}}'])
    op = EditOperation(post_id="p1", op="rewrite", instruction="Shorter", network="x")

    assert (await _run_edit_op(ctx, op, 0))["success"]
    settings = _merged(ctx)["per_connection_settings"]
    assert settings[X2]["parts_override"] == [SHORT] and X1 not in settings
    assert "@one (X) already got this post, so its text can't change there." in take_added_account_notes(ctx.state)


# --- re-adapt: never a version this turn set, nor an own one on the main network ---------------


class _Writer:
    def __init__(self):
        self.platforms: list[str] = []

    async def __call__(self, brief, run_id, target):
        self.platforms.append(target.profile.platform)
        return WriterOutput(text=f"New {target.profile.platform} take.")


async def test_a_shared_edit_keeps_an_own_version_on_the_main_network_and_names_it():
    edited = "Sourdough every Friday — come early."
    ctx = FakeCtx(_state("add 'come early'", x2_own=[SHORT]), responses=[f'{{"text": "{edited}", "parts": null}}'])
    op = EditOperation(post_id="p1", op="polish", instruction="Add 'come early'")
    writer = _Writer()

    assert (await _run_edit_op(ctx, op, 0))["success"]
    notes = await refresh_edited_versions(ctx, write=writer, style=_no_style)

    merged = _merged(ctx)
    assert merged["post"] == edited
    assert merged["per_connection_settings"][X2]["parts_override"] == [SHORT]  # never wiped by the edit
    assert merged["per_connection_settings"][TH]["parts_override"] == ["New threads take."]  # followed it
    assert writer.platforms == ["threads"]
    assert "@two (X) keeps its own text, so this edit didn't change it there." in notes


async def test_a_version_this_turn_set_is_not_re_adapted_after_a_shared_edit():
    """"Make it shorter, and set the Threads text to: …": Threads keeps the dictated words, X2 follows."""
    dictated = "Fresh loaves every Friday at nine."
    ctx = FakeCtx(_state(f"make it shorter, and set the Threads text to: {dictated}"),
                  responses=[f'{{"text": "{SHORT}", "parts": null}}'])
    ops = [EditOperation(post_id="p1", op="replace", instruction=dictated, network="threads"),
           EditOperation(post_id="p1", op="rewrite", instruction="Make it shorter")]
    runnable, rejected = _split_conflicting_ops(ops)
    assert not rejected
    results = await run_in_post_order(runnable, lambda i, op: _run_edit_op(ctx, op, i))
    writer = _Writer()

    assert [r["success"] for r in results] == [True, True]
    notes = await refresh_edited_versions(ctx, write=writer, style=_no_style)

    merged = _merged(ctx)
    assert merged["post"] == SHORT
    assert merged["per_connection_settings"][TH]["parts_override"] == [dictated]
    assert writer.platforms == []  # X2 shares the main profile: the shared text; Threads was set this turn
    assert not any("keeps its own text" in n for n in notes)


async def test_a_version_the_user_asked_for_earlier_survives_a_later_shared_edit():
    """A dictated or "just for" version on another network (marked own) is kept and named; an
    unmarked adapted one follows the shared text."""
    state = _state("add 'come early'")
    state["posts"][0][OWN_VERSIONS_KEY] = [TH]
    edited = "Sourdough every Friday — come early."
    ctx = FakeCtx(state, responses=[f'{{"text": "{edited}", "parts": null}}'])
    writer = _Writer()

    assert (await _run_edit_op(ctx, EditOperation(post_id="p1", op="polish", instruction="Add it"), 0))["success"]
    notes = await refresh_edited_versions(ctx, write=writer, style=_no_style)

    merged = _merged(ctx)
    assert merged["per_connection_settings"][TH]["parts_override"] == [THREADS_TEXT] and merged[OWN_VERSIONS_KEY] == [TH]
    assert writer.platforms == []
    assert "@th (Threads) keeps its own text, so this edit didn't change it there." in notes


# --- op="replace": the user's words as written --------------------------------------------------


async def test_a_dictated_threads_text_is_stored_as_the_user_wrote_it():
    message = "Set the Threads text to:\nFresh loaves   every Friday.\nCome by at nine!"
    ctx = FakeCtx(_state(message), responses=[])
    # The planner's copy lost the line breaks: the user's own span is what is stored.
    op = EditOperation(post_id="p1", op="replace", instruction="Fresh loaves every Friday. Come by at nine!",
                       network="threads")

    result = await _run_edit_op(ctx, op, 0)

    assert result["success"] and not ctx.run_calls
    assert _merged(ctx)["per_connection_settings"][TH]["parts_override"] == [
        "Fresh loaves   every Friday.\nCome by at nine!"]
    assert _merged(ctx)["post"] == SHARED


async def test_a_dictated_text_that_is_not_the_users_words_stores_nothing():
    ctx = FakeCtx(_state("set the Threads text to something catchy"), responses=[])
    op = EditOperation(post_id="p1", op="replace", instruction="Catchy sourdough line!", network="threads")

    result = await _run_edit_op(ctx, op, 0)

    assert not result["success"] and result["reason"] == UNQUOTED_TEXT
    assert "_pending_update:p1" not in ctx.state


def test_the_planner_sees_each_account_by_id_when_a_network_holds_two():
    payload = edit_planner_payload(_state("just for @two"))
    assert f"- {X2}: X @two" in payload
    assert "[1] goes to X @one, X @two, Threads @th" in payload
    assert f"[1] Threads @th version: {THREADS_TEXT}" in payload


@pytest.mark.parametrize("raw, ids", [("x-1, x-2", ["x-1", "x-2"]), (["x-2"], ["x-2"]), ("null", []), (None, [])])
def test_connection_ids_is_one_string_of_ids(raw, ids):
    assert EditOperation(post_id="p1", op="polish", instruction="x", connection_ids=raw).account_ids == ids


@pytest.mark.parametrize(
    "raw, normalized",
    [
        ("','", ""),
        ("''", ""),
        ('["", ""]', ""),
        ("[]", ""),
        ("'abc-123', 'def-456'", "abc-123,def-456"),
        (["", "'"], ""),
        ("3f2b8c1e-9d4a-4c7b-8e2f-1a2b3c4d5e6f", "3f2b8c1e-9d4a-4c7b-8e2f-1a2b3c4d5e6f"),
    ],
)
def test_junk_planner_connection_ids_name_no_account(raw, normalized):
    """Quotes and brackets around the planner's ids are no id of their own."""
    assert EditOperation(post_id="p1", op="polish", instruction="x", connection_ids=raw).connection_ids == normalized


async def test_a_card_typed_version_on_another_network_survives_a_shared_edit():
    """Fix round 1: a Threads text typed on the card (marked by the card PUT) is not re-adapted."""
    state = _state("add 'come early'")
    state["posts"][0][OWN_VERSIONS_KEY] = [TH]  # as ``card_edit._mark_own_versions`` leaves it
    state["posts"][0]["saved_revision"] = state["posts"][0]["updated_at"] = LATER
    edited = "Sourdough every Friday — come early."
    ctx = FakeCtx(state, responses=[f'{{"text": "{edited}", "parts": null}}'])
    writer = _Writer()

    assert (await _run_edit_op(ctx, EditOperation(post_id="p1", op="polish", instruction="Add it"), 0))["success"]
    await refresh_edited_versions(ctx, write=writer, style=_no_style)

    merged = _merged(ctx)
    assert merged["post"] == edited and writer.platforms == []
    assert merged["per_connection_settings"][TH]["parts_override"] == [THREADS_TEXT]
    assert merged[OWN_VERSIONS_KEY] == [TH]


async def test_an_unmarked_adapted_version_follows_the_shared_text():
    state = _state("add 'come early'")
    edited = "Sourdough every Friday — come early."
    ctx = FakeCtx(state, responses=[f'{{"text": "{edited}", "parts": null}}'])
    writer = _Writer()

    assert (await _run_edit_op(ctx, EditOperation(post_id="p1", op="polish", instruction="Add it"), 0))["success"]
    await refresh_edited_versions(ctx, write=writer, style=_no_style)
    assert writer.platforms == ["threads"]


async def test_a_dictated_version_alone_is_not_billed():
    """Plan D11: no writer ran, so the turn is free."""
    from app.agents.graph.pipeline.edits import edit_dispatch_node
    from app.agents.graph.pipeline.schemas import EditPlan

    dictated = "Fresh loaves every Friday."
    ctx = FakeCtx(_state(f"set the Threads text to: {dictated}"), responses=[])
    event = await edit_dispatch_node(ctx, EditPlan(operations=[
        EditOperation(post_id="p1", op="replace", instruction=dictated, network="threads")]))

    assert event.output["updated"] == 1 and ctx.state.get("_noop") is True
    assert _merged(ctx)["per_connection_settings"][TH]["parts_override"] == [dictated]


async def test_a_written_version_is_still_billed():
    from app.agents.graph.pipeline.edits import edit_dispatch_node
    from app.agents.graph.pipeline.schemas import EditPlan

    ctx = FakeCtx(_state("a shorter Threads version"), responses=[f'{{"text": "{SHORT}", "parts": null}}'])
    event = await edit_dispatch_node(ctx, EditPlan(operations=[
        EditOperation(post_id="p1", op="rewrite", instruction="Shorter", network="threads")]))

    assert event.output["updated"] == 1 and not ctx.state.get("_noop")


async def test_a_mark_whose_version_went_never_comes_back_on_an_adapted_text():
    """"Use the shared text" on Threads left its mark behind: Threads now takes the shared text (one text on
    every network by default, no writer runs), and the mark must not count as the user's own the
    turn after."""
    state = _state("add 'come early'")
    state["posts"][0]["per_connection_settings"][TH] = {"target": True}
    state["posts"][0][OWN_VERSIONS_KEY] = [TH]
    ctx = FakeCtx(state, responses=['{"text": "Sourdough every Friday — come early.", "parts": null}'])
    writer = _Writer()

    assert (await _run_edit_op(ctx, EditOperation(post_id="p1", op="polish", instruction="Add it"), 0))["success"]
    await refresh_edited_versions(ctx, write=writer, style=_no_style)

    merged = _merged(ctx)
    assert writer.platforms == [] and not merged["per_connection_settings"][TH].get("parts_override")
    assert merged[OWN_VERSIONS_KEY] == []
