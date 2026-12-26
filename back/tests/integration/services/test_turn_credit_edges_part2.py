"""What a chat turn reserves, at its edges (the review's minor findings): two copies in a
free turn, a free action done in part with a page the turn read, a reservation released when an op raises, and a
translation into the post's own language that makes no copy."""

from __future__ import annotations

import pytest

from app.agents.graph.agent_v2 import executor
from app.agents.graph.agent_v2.adapters import ActionResult
from app.agents.graph.agent_v2.apply_tool import BATCH_KEY
from app.agents.graph.agent_v2.calendar_adapters import any_done
from app.agents.graph.pipeline import copy_versions, edits
from app.agents.graph.pipeline.edit_versions import refresh_edited_versions
from app.agents.graph.pipeline.schemas import EditOperation, EditPlan, WriterOutput
from app.agents.tools.post_language import language_stamp
from app.services import turn_credits as tc
from app.services.sessions.accounts import CONTEXTS_KEY, NETWORK_VERSIONS_KEY
from tests.factories import make_user
from tests.factories.credits import make_credit_purchase
from tests.support.fakes.graph import FakeCtx

pytestmark = pytest.mark.integration

X1, TH = "x-1", "threads-1"


def _funded(db, credits: float):
    user = make_user(db)
    make_credit_purchase(db, user, credits=credits)
    db.commit()
    return user


# --- 2. two copies in a free turn ---------------------------------------------------------------- #
async def test_two_copies_in_a_free_turn_are_each_rewritten(db, monkeypatch):
    user = _funded(db, 5)
    monkeypatch.setattr(copy_versions, "_accounts", lambda state, ids: [
        (X1, "x", {"platform": "x"}),
        (TH, "threads", {"platform": "threads", "text_limit": 500, "thread_state": "available"})])
    monkeypatch.setattr("app.agents.graph.pipeline.edit_versions._writer_slug", lambda state, post: "sonnet")

    async def saved(state):
        return []

    async def write(brief, run_id, target):
        return WriterOutput(text="The copy, for Threads.")

    monkeypatch.setattr("app.agents.graph.pipeline.edit_drafts.write_saved_drafts", saved)
    monkeypatch.setattr("app.agents.graph.pipeline.versions._model_writer", lambda ctx, slug: write)
    # Threads' own instructions make its copy a rewrite (else the copy keeps the text, free).
    monkeypatch.setattr("app.agents.graph.pipeline.versions.account_instructions",
                        lambda state, **kw: lambda aid, ctx: "Write in lowercase." if aid == TH else "")
    state = {"posts": [{"id": c, "post": "The X words.", "parts": None} for c in ("c1", "c2")], "_noop": True}
    done = [{"code": "duplicated", "params": {"retargeted": True, "source_account": X1}, "session_post_id": c,
             "connection_ids": [TH]} for c in ("c1", "c2")]
    with tc.metered(user.id) as meter:
        line = await copy_versions.fit_copies(FakeCtx(state=state), state, done)
        assert not meter.holds
    assert line == "" and [p["post"] for p in state["posts"]] == ["The copy, for Threads."] * 2
    assert state[NETWORK_VERSIONS_KEY] == 2


# --- 3. a free action done in part with what the turn read --------------------------------------- #
DRAFT = {"kind": "manage", "op": "save_draft", "targets": ["1", "2"]}
LINK = {tc.TURN_CHARGES_KEY: {"link:u": {"part": "links"}}}


@pytest.mark.parametrize("some_done,free", [(True, False), (False, True)])
async def test_a_free_action_done_in_part_pays_for_the_read(db, monkeypatch, some_done, free):
    user = _funded(db, 50)

    async def one(ctx, action, made=None):
        yield ActionResult(ok=False, noop=True, text="Saved 1 of 2.", some_done=some_done)

    monkeypatch.setitem(executor.ADAPTERS, "manage", one)
    state = {"posts": [{"id": "p1", "post": "One."}, {"id": "p2", "post": "Two."}], "_user_id": str(user.id),
             "_reply_language": "English",
             BATCH_KEY: {"turn": "i1", "actions": [DRAFT], "message": "", "said_beside": False, "held": []}, **LINK}
    with tc.metered(user.id):
        [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    assert state["_noop"] is free


def test_an_op_that_ended_ok_is_part_of_the_action_done():
    saved = {"op": "save_draft", "ok": True, "code": "draft_saved", "session_post_id": "p1"}
    failed = {"op": "save_draft", "ok": False, "code": "failed", "session_post_id": "p2"}
    opened = {"op": "open", "ok": True, "code": "opened"}
    assert any_done([saved, failed]) and not any_done([failed])
    assert not any_done([opened, failed]) and any_done([opened], opens=True)


# --- 4 and 6. a translation's reservation -------------------------------------------------------- #
async def _translate(db, monkeypatch, credits, languages):
    user, ran = _funded(db, credits), []

    async def op(ctx, operation, index, **_k):
        ran.append(operation.target_language)
        if operation.target_language == "English":
            return {"success": True, "kind": "same_language", "language": "English", "post_id": "p1"}
        return {"success": True, "kind": "created", "post_id": f"copy{index}", "writer": "gemini-hydrogen"}

    async def plan(ctx, node_input):
        return EditPlan(operations=[EditOperation(post_id="p1", op="translate", instruction="translate",
                                                  target_language=lang) for lang in languages]), None

    monkeypatch.setattr(edits, "_run_edit_op", op)
    monkeypatch.setattr(edits, "resolve_edit_plan", plan)
    post = {"id": "p1", "post": "Text.", "parts": None, **language_stamp("Text.", "English")}
    state = {"posts": [post], "_turn_message": "translate it", "models": {"slug": "gemini-hydrogen"}}
    with tc.metered(user.id) as meter:
        event = await edits.edit_dispatch_node(FakeCtx(state=state), None)
        return ran, event.output, tc.owed_by(user.id), dict(meter.holds)


@pytest.mark.parametrize("raises", ["Spanish", "German"])
async def test_no_reservation_is_held_after_an_op_raised(db, monkeypatch, raises):
    user, ran = _funded(db, 50), []

    async def op(ctx, operation, index, **_k):
        ran.append(index)
        if operation.target_language == raises:
            raise RuntimeError("the writer broke")
        return {"success": True, "kind": "created", "post_id": f"copy{index}"}

    async def plan(ctx, node_input):
        return EditPlan(operations=[EditOperation(post_id="p1", op="translate", instruction="translate",
                                                  target_language=lang) for lang in ("Spanish", "German")]), None

    monkeypatch.setattr(edits, "_run_edit_op", op)
    monkeypatch.setattr(edits, "resolve_edit_plan", plan)
    state = {"posts": [{"id": "p1", "post": "Text.", "parts": None}], "_turn_message": "translate it"}
    with tc.metered(user.id) as meter:
        with pytest.raises(RuntimeError):
            await edits.edit_dispatch_node(FakeCtx(state=state), None)
        assert meter.holds == {} and tc.turn_acts(state) == {}


# --- 5. an edit's versions: a later reserve() raises --------------------------------------------- #
async def test_a_later_reserve_that_raises_releases_the_earlier_ones(db, monkeypatch):
    user = _funded(db, 50)
    real, calls = tc.reserve, []

    async def reserve(acts, **kw):
        calls.append(kw)
        if len(calls) > 1:
            raise RuntimeError("the database went away")
        return await real(acts, **kw)

    async def write(brief, run_id, target):
        raise AssertionError("no writer runs")

    async def no_style(account_id, context, query):
        return ""

    monkeypatch.setattr(tc, "reserve", reserve)
    versions = {TH: {"target": True, "parts_override": ["Old Threads text."]}}
    state = {
        "social_connection_id": X1, "social_connection_platform": "x", "_social_connection_data": {"verified_type": None},
        "social_connection_ids": [X1, TH],
        CONTEXTS_KEY: {TH: {"platform": "threads", "username": "th", "text_limit": 500, "thread_state": "available"}},
        "posts": [{"id": p, "post": "Old text.", "parts": None, "is_thread": False,
                   "per_connection_settings": versions} for p in ("p1", "p2")],
        **{f"_pending_update:{p}": {"post_id": p, "content": f"Edited {p}.", "parts": None} for p in ("p1", "p2")},
    }
    with tc.metered(user.id) as meter:
        with pytest.raises(RuntimeError):
            await refresh_edited_versions(FakeCtx(state=state), write=write, style=no_style)
        assert len(calls) == 2 and meter.holds == {} and tc.owed_by(user.id) == 0


# --- 3, through the real manage adapter (qa FIX on) ------------------------------------ #
async def _same(state, text, *a, **_k):
    return text


async def _no_written(*_a, **_k):
    return None


@pytest.fixture()
def plain_reply(monkeypatch):
    """The reply's wording only (no model writes it); the adapter, the save and the executor are the real ones."""
    monkeypatch.setattr("app.agents.graph.manage_finalize.written_reply", _no_written)
    monkeypatch.setattr("app.agents.graph.manage_finalize.localize_reply", _same)
    monkeypatch.setattr("app.agents.graph.reply_language.localize_reply", _same)


@pytest.mark.parametrize("second,free", [("Two.", False), ("", False), (None, True)])
async def test_a_board_save_done_in_part_pays_for_the_read(db, plain_reply, second, free):
    """``None``: neither post can be saved (both empty), the turn stays free whole."""
    user = _funded(db, 50)
    posts = [{"id": "p1", "post": "One." if second is not None else ""}, {"id": "p2", "post": second or ""}]
    state = {"posts": posts, "_user_id": str(user.id), "_reply_language": "English",
             BATCH_KEY: {"turn": "i1", "actions": [DRAFT], "message": "", "said_beside": False, "held": []}, **LINK}
    with tc.metered(user.id):
        [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    [entry] = state[executor.LEDGER_KEY]["done"].values()
    assert (entry["ok"], entry["some_done"]) == (second == "Two.", second is not None)
    assert state["_noop"] is free


@pytest.mark.parametrize("oks,free", [((True, False), False), ((False, False), True)])
async def test_a_calendar_save_done_in_part_pays_for_the_read(db, monkeypatch, plain_reply, oks, free):
    from app.agents.graph.pipeline.schedule_ops import TURN_ACTIONS_KEY

    cal = ["0c5b2a4e-1f0d-4a3b-9d2e-111111111111", "0c5b2a4e-1f0d-4a3b-9d2e-222222222222"]

    async def apply(ctx, plan):  # what schedule_apply did: the first saved, the second not (or neither)
        ctx.state[TURN_ACTIONS_KEY] = [{"op": "save_draft", "ok": ok, "code": "draft_saved" if ok else "failed",
                                        "post_id": pid} for pid, ok in zip(cal, oks)]
        return {"actions": 2}

    async def finalize(ctx, summary):
        return None

    async def listed(*_a, **_k):
        return None

    monkeypatch.setattr("app.agents.graph.pipeline.schedule.schedule_apply_node", apply)
    monkeypatch.setattr("app.agents.graph.schedule_finalize.schedule_finalize_node", finalize)
    monkeypatch.setattr("app.agents.graph.agent_v2.calendar_adapters._list", listed)
    user = _funded(db, 50)
    action = {"kind": "manage", "op": "save_draft", "targets": [f"cal:{c}" for c in cal]}
    state = {"posts": [], "_user_id": str(user.id), "_reply_language": "English", "_noop": True,
             BATCH_KEY: {"turn": "i1", "actions": [action], "message": "", "said_beside": False, "held": []}, **LINK}
    with tc.metered(user.id):
        [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    [entry] = state[executor.LEDGER_KEY]["done"].values()
    assert (entry["ok"], entry["some_done"]) == (False, not free)
    assert state["_noop"] is free
