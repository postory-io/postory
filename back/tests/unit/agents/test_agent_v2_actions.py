"""Agent v2, S4–S5: the edit, thread, schedule, publish, manage and image actions —
their refs, checks, the plans their adapters hand today's nodes, dependent composites, the turn's setup
undo and billing — and the C1 qa fixes (a failed link read is free; the user's own text kept exactly).

No model call: the executor runs scripted adapters; the edit path runs today's ``edit_dispatch`` up to
its writers.
"""

from __future__ import annotations

import pytest

from app.agents.graph.agent_v2 import executor, refs
from app.agents.graph.agent_v2.actions import Batch, CreateAction, EditAction, ScheduleAction
from app.agents.graph.agent_v2.adapters import ActionResult
from app.agents.graph.agent_v2.apply_tool import BATCH_KEY
from app.agents.graph.agent_v2.calendar_adapters import schedule_ops
from app.agents.graph.agent_v2.edit_adapters import edit_plan
from app.agents.graph.agent_v2.validate import check_batch, exact_copies, user_span
from app.agents.shared.turn_quotes import AGENT_READ
from tests.support.fakes.graph import FakeCtx

pytestmark = pytest.mark.unit

CAL_ID = "0c5b2a4e-1f0d-4a3b-9d2e-111111111111"
ACCOUNTS = [{"id": "x1", "platform": "x", "name": "Main"}, {"id": "x2", "platform": "x", "name": "Second"},
            {"id": "b1", "platform": "bluesky", "name": "Sky"}]


def _batch_state(actions: list[dict], **extra) -> dict:
    return {"posts": [], BATCH_KEY: {"turn": "i1", "actions": actions, "message": "On it.", "said_beside": True},
            "_noop": False, **extra}


def _codes(state: dict, actions: list[dict]) -> list[tuple]:
    batch = Batch.model_validate({"actions": actions})
    return [(e["action"], e["field"], e["code"]) for e in check_batch(state, batch.actions, [])]


async def _run(state: dict) -> list:
    return [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]


# --- refs and dependent composites ----------------------------------------------------------- #
async def test_create_then_edit_its_post_then_save_it(monkeypatch):
    """"Write a post about the launch and make it shorter, then save it": $1 is the post action 1 made,
    read after its barrier, for both later actions."""
    seen: dict = {}

    async def create(ctx, action, made=None):
        ctx.state["_pending_post:n1"] = {"id": "n1", "post": "Launch day", "created_at": "1"}
        yield ActionResult(ok=True, noop=False, text="Wrote it.", post_ids=["n1"])

    async def edit(ctx, action, made=None):
        targets = await refs.resolve(ctx.state, action.targets, made, on_board=True)
        seen["edit"] = (targets.board, [p["id"] for p in ctx.state["posts"]])
        yield ActionResult(ok=True, noop=False, text="Shorter.")

    async def manage(ctx, action, made=None):
        seen["save"] = (await refs.resolve(ctx.state, action.targets, made, on_board=False)).board
        yield ActionResult(ok=True, noop=True, text="Saved.")

    for kind, fake in (("create", create), ("edit", edit), ("manage", manage)):
        monkeypatch.setitem(executor.ADAPTERS, kind, fake)
    state = _batch_state([{"kind": "create", "brief": "launch"},
                          {"kind": "edit", "targets": ["$1"], "instruction": "shorter"},
                          {"kind": "manage", "op": "save_draft", "targets": ["$1"]}])
    events = await _run(state)
    assert seen == {"edit": (["n1"], ["n1"]), "save": ["n1"]}
    assert state["_noop"] is False
    assert [p.text for e in events if e.content for p in e.content.parts or [] if p.text][-1] == \
        "Wrote it.\n\nShorter.\n\nSaved."


async def test_a_failed_create_skips_what_names_it_and_a_failed_edit_skips_the_save_of_that_post(monkeypatch):
    ran: list = []

    async def fake(ctx, action, made=None):
        ran.append(action.kind)
        yield ActionResult(ok=action.kind == "manage", noop=True, text=action.kind)

    for kind in ("create", "edit", "manage", "schedule"):
        monkeypatch.setitem(executor.ADAPTERS, kind, fake)
    monkeypatch.setattr("app.agents.graph.reply_language.localize_reply", _english)
    state = _batch_state([{"kind": "create", "brief": "x"},
                          {"kind": "edit", "targets": ["$1"], "instruction": "shorter"},
                          {"kind": "edit", "targets": ["2"], "instruction": "shorter"},
                          {"kind": "schedule", "op": "schedule", "targets": ["2"], "at": "2026-12-04T10:00"},
                          {"kind": "manage", "op": "save_draft", "targets": ["3"]}])
    await _run(state)
    assert ran == ["create", "edit", "manage"]       # edit $1 and the schedule of the edited post 2 skipped
    done = state[executor.LEDGER_KEY]["done"]
    assert [done[k]["code"] for k in "12345"] == ["", "dependency_failed", "", "dependency_failed", ""]


async def _english(state, text, **kw):
    return text


def test_depends_on_names_refs_and_earlier_changes_of_the_same_post():
    edit = {"kind": "edit", "targets": ["2"]}
    image = {"kind": "image", "target": "$1"}
    assert executor.depends_on({"kind": "schedule", "targets": ["2"]}, [{"kind": "create"}, edit]) == [2]
    assert executor.depends_on({"kind": "publish", "target": "$1"}, [{"kind": "create"}, image]) == [1, 2]
    assert executor.depends_on({"kind": "edit", "targets": ["2"]}, [edit]) == []   # a change waits on no change
    # "Publish it in this community": the publish waits on the setting, never goes out without it.
    community = {"kind": "schedule", "op": "set_settings", "targets": ["1"]}
    assert executor.depends_on({"kind": "publish", "target": "1"}, [community]) == [1]
    assert executor.depends_on({"kind": "publish", "target": "1"}, [{**community, "op": "cancel"}]) == []


async def test_a_calendar_post_is_opened_and_edited_by_id_while_another_post_is_selected(monkeypatch):
    """"Shorten my Friday post" with post 1 selected: the Friday post opens onto the board and the plan's one
    op names its board id; neither the selection's scope nor a position moves it to post 1."""
    from app.agents.graph.pipeline import edits

    def opened(user_id, state, post_id):
        assert post_id == CAL_ID
        return {"id": "b-fri", "post": "Friday text", "saved_draft_id": CAL_ID}

    monkeypatch.setattr(refs, "_open", opened)
    state = {"_user_id": "u1", "selected_post_id": "p1", "_turn_message": "скороти мій пост на п'ятницю",
             "posts": [{"id": "p1", "post": "Selected one"}]}
    targets = await refs.resolve(state, [f"cal:{CAL_ID}"], {}, on_board=True)
    assert targets.board == ["b-fri"] and [p["id"] for p in state["posts"]] == ["p1", "b-fri"]
    # Named again in the same batch (a schedule after the edit): the board copy, never a second open.
    again = await refs.resolve(state, [f"cal:{CAL_ID}"], {}, on_board=False)
    assert again.board == ["b-fri"] and again.calendar == []

    action = EditAction.model_validate({"kind": "edit", "targets": [f"cal:{CAL_ID}"], "instruction": "shorter",
                                        "mode": "rewrite", "length": "shorter"})
    plan = edit_plan(action, targets.board)
    assert plan["scope"] == "all" and [op["post_id"] for op in plan["operations"]] == ["b-fri"]

    ran: list = []

    async def stop(runnable, run):
        ran.extend(op.post_id for _i, op in runnable)
        raise RuntimeError("stop before the writers")

    monkeypatch.setattr(edits, "run_in_post_order", stop)
    with pytest.raises(RuntimeError, match="stop before"):
        await edits.edit_dispatch_node(FakeCtx(state), plan)
    assert ran == ["b-fri"]


async def test_a_calendar_post_that_is_not_the_users_is_not_found(monkeypatch):
    monkeypatch.setattr(refs, "_open", lambda user_id, state, post_id: None)
    state = {"_user_id": "u1", "posts": []}
    targets = await refs.resolve(state, [f"cal:{CAL_ID}"], {}, on_board=True)
    assert targets.code == "not_found" and targets.board == [] and state["posts"] == []
    assert (await refs.resolve(state, ["$1"], {1: []}, on_board=True)).code == "made_nothing"


# --- checks of the action kinds -------------------------------------------------------------- #
def test_thread_part_ops_need_a_thread_and_parts_that_exist():
    single = {"id": "p1", "post": "One"}
    thread = {"id": "p2", "post": "A", "parts": ["A", "B", "C"]}
    state = {"_turn_message": "додай ще одну частину", "posts": [single, thread]}
    assert _codes(state, [{"kind": "thread", "target": "1", "ops": [{"op": "add", "text": "Two"}]}]) == []
    assert ("not_a_thread" in {c for _n, _f, c in _codes(
        state, [{"kind": "thread", "target": "1", "ops": [{"op": "remove", "part": 1}]}])})
    assert ("no_such_part" in {c for _n, _f, c in _codes(
        state, [{"kind": "thread", "target": "2", "ops": [{"op": "edit", "part": 7, "text": "x"}]}])})
    assert ("needs_text" in {c for _n, _f, c in _codes(
        state, [{"kind": "thread", "target": "2", "ops": [{"op": "add"}]}])})


def test_a_setting_is_the_agents_read_and_a_community_only_a_link_or_id():
    link = "https://x.com/i/communities/1789"
    state = {"_turn_message": "так, туди", "posts": [{"id": "p1"}]}
    good = {"kind": "schedule", "op": "set_settings", "targets": ["1"], "settings": [
        {"key": "community_id", "value": f'"{link}"', "network": "X"}]}
    assert _codes(state, [good]) == []
    named = {**good, "settings": [{"key": "community_id", "value": '"Build in Public"', "network": "X"}]}
    assert _codes(state, [named]) == [(1, "settings.value", "needs_community_link")]

    replies = {"kind": "schedule", "op": "set_settings", "targets": ["1"], "settings": [
        {"key": "reply_settings", "value": '"following"', "network": "X"}]}
    assert _codes(state, [replies]) == []
    ops = schedule_ops(ScheduleAction.model_validate(replies), refs.Targets(board=["p1"]))
    assert ops == [{"action": "set_settings", "settings": [
        {"key": "reply_settings", "value": '"following"', "value_quote": AGENT_READ,
         "network": "X", "connection_ids": [], "accounts_quote": ""}],
        "list": "board", "post_id": "p1", "named_by": "number"}]


def test_set_accounts_add_names_known_accounts():
    state = {"_turn_message": "додай мій другий акаунт X", "posts": [{"id": "p1"}],
             "_connected_accounts": ACCOUNTS}
    add = {"kind": "schedule", "op": "set_accounts", "targets": ["1"], "accounts": ["x2"],
           "accounts_mode": "add"}
    assert _codes(state, [add]) == []
    assert ("accounts", "unknown_account") in [(f, c) for _n, f, c in _codes(state, [{**add, "accounts": ["x9"]}])]
    assert ("accounts_mode", "needs_accounts") in [
        (f, c) for _n, f, c in _codes(state, [{**add, "accounts_mode": ""}])]
    ops = schedule_ops(ScheduleAction.model_validate(add), refs.Targets(board=["p1"]))
    assert ops == [{"action": "set_accounts", "connection_ids": ["x2"], "accounts_quote": AGENT_READ,
                    "accounts_mode": "add", "list": "board", "post_id": "p1", "named_by": "number"}]
    # "Add Bluesky and Threads": one op per network.
    state["_turn_message"] = "додай Bluesky і Threads до цього поста"
    nets = {"kind": "schedule", "op": "set_accounts", "targets": ["1"], "networks": ["Bluesky", "Threads"],
            "accounts_mode": "add"}
    assert _codes(state, [nets]) == []
    ops = schedule_ops(ScheduleAction.model_validate(nets), refs.Targets(board=["p1"]))
    assert [(o["network"], o["network_quote"]) for o in ops] == [("Bluesky", AGENT_READ), ("Threads", AGENT_READ)]


def test_a_move_needs_a_time():
    state = {"_turn_message": "так, на завтра о 9", "posts": [{"id": "p1"}]}
    ok = {"kind": "schedule", "op": "schedule", "targets": ["1"], "at": "2026-11-29T09:00"}
    assert _codes(state, [ok]) == []
    assert _codes(state, [{**ok, "op": "move", "at": ""}]) == [(1, "at", "needs_time")]


def test_restore_needs_a_calendar_post():
    state = {"_turn_message": "збережи обидва", "posts": [{"id": "p1"}, {"id": "p2"}]}
    assert ("targets", "restore_needs_cal") in [
        (f, c) for _n, f, c in _codes(state, [{"kind": "manage", "op": "restore", "targets": ["1"]}])]
    assert _codes(state, [{"kind": "manage", "op": "save_draft", "targets": ["1", "2"]}]) == []
    assert _codes(state, [{"kind": "manage", "op": "undo"}]) == []


# --- billing --------------------------------------------------------------------------------- #
@pytest.mark.parametrize("kinds", [("create", "manage"), ("manage", "create")])
async def test_a_billable_action_with_a_free_one_bills_the_turn(monkeypatch, kinds):
    async def fake(ctx, action, made=None):
        yield ActionResult(ok=True, noop=action.kind != "create", text=action.kind)

    for kind in kinds:
        monkeypatch.setitem(executor.ADAPTERS, kind, fake)
    actions = [{"kind": "create", "brief": "x"} if k == "create" else {"kind": "manage", "op": "undo"}
               for k in kinds]
    state = _batch_state(actions)
    await _run(state)
    assert state["_noop"] is False


async def test_free_actions_alone_leave_the_turn_free(monkeypatch):
    async def fake(ctx, action, made=None):
        yield ActionResult(ok=True, noop=True, text="Saved.")

    monkeypatch.setitem(executor.ADAPTERS, "manage", fake)
    state = _batch_state([{"kind": "manage", "op": "save_draft", "targets": ["1"]}],
                         posts=[{"id": "p1"}])
    await _run(state)
    assert state["_noop"] is True


async def test_a_link_that_could_not_be_read_is_free_with_no_batch_and_with_one(monkeypatch):
    from app.agents.graph.pipeline.link_prefetch import LINK_READ_FAILED_KEY

    failed = {LINK_READ_FAILED_KEY: {"url": "https://youtu.be/x"}}
    state = {"posts": [], "_noop": False, **failed}           # the agent only said it could not read it
    await _run(state)
    assert state["_noop"] is True

    async def create(ctx, action, made=None):  # create_finalize marks a link_error turn free
        yield ActionResult(ok=False, noop=True, text="I couldn't read that video.")

    monkeypatch.setitem(executor.ADAPTERS, "create", create)
    state = _batch_state([{"kind": "create", "brief": "x", "source": "link", "url": "https://youtu.be/x"}],
                         **failed)
    await _run(state)
    assert state["_noop"] is True

    plain = {"posts": [], "_noop": False}                       # a chat turn with no link still bills
    await _run(plain)
    assert plain["_noop"] is False


# --- the setup undo over a batch -------------------------------------------------------------- #
async def test_two_setup_actions_on_one_post_undo_to_the_state_before_both(monkeypatch):
    from app.agents.graph.pipeline.setup_undo import TURN_SETUP_UNDO_KEY, record_setup_undo, start_turn
    from app.agents.tools.post_undo import LAST_CHANGE_KEY, change_delta, undo_targets

    before = {"id": "p1", "post": "x", "social_connection_id": "x1", "community_id": None}
    states = [dict(before), {**before, "community_id": "1789"}]
    runs: list = []

    async def fake(ctx, action, made=None):
        start_turn(ctx.state)            # as schedule_ops.run_plan does on every run
        n = len(runs)
        runs.append(n)
        record_setup_undo(ctx.state, "p1", states[n],
                          [{"connection_id": "x1", "scheduled_at": "2026-12-04T10:00:00Z", "mode": "auto"}] if n
                          else [])
        yield ActionResult(ok=True, noop=True, text=f"setup {n + 1}")

    monkeypatch.setitem(executor.ADAPTERS, "schedule", fake)
    start = {"posts": [dict(before)], "archived_posts": []}
    state = _batch_state([
        {"kind": "schedule", "op": "set_settings", "targets": ["1"], "settings": [{"key": "community_id", "value": "null", "value_quote": "x"}]},
        {"kind": "schedule", "op": "set_settings", "targets": ["1"], "settings": [{"key": "reply_settings", "value": "null", "value_quote": "x"}]},
    ], posts=[{**before, "community_id": "1789", "reply_settings": "following"}])
    await _run(state)
    rows = state[TURN_SETUP_UNDO_KEY]
    assert len(rows) == 1 and rows[0]["before"]["community_id"] is None
    assert [c["connection_id"] for c in rows[0]["cancelled"]] == ["x1"]

    record = change_delta(start, state["posts"], [], rows)[LAST_CHANGE_KEY]
    assert [e["post_id"] for e in record["setup"]] == ["p1"]
    targets = undo_targets({"posts": state["posts"], "archived_posts": [], LAST_CHANGE_KEY: record})
    assert [e["before"]["community_id"] for e in targets["setup"]] == [None]


def test_coalesce_keeps_the_earliest_before_and_every_cancelled_delivery():
    kept = [{"post_id": "p1", "before": {"a": 1}, "cancelled": [{"connection_id": "x1"}]}]
    fresh = [{"post_id": "p1", "before": {"a": 2}, "cancelled": [{"connection_id": "x2"}]},
             {"post_id": "p2", "before": {"a": 3}, "cancelled": []}]
    rows = executor.coalesce_setup_undo(kept, fresh)
    assert rows == [{"post_id": "p1", "before": {"a": 1}, "cancelled": [{"connection_id": "x1"},
                                                                        {"connection_id": "x2"}]},
                    {"post_id": "p2", "before": {"a": 3}, "cancelled": []}]


# --- the user's own text, exactly (qa C1 round 1) -------------------------------------------- #
def test_the_users_text_is_kept_with_its_own_dashes_and_lines():
    message = "збережи мої слова:\nПерший рядок.\nДругий рядок — без змін!"
    retyped = "Перший рядок. Другий рядок — без змін!"
    assert user_span([message], retyped) == "Перший рядок.\nДругий рядок — без змін!"
    assert user_span([message], "Перший рядок. Другий рядок - без змін!") is None   # a dash changed

    state = {"_turn_message": message, "posts": []}
    action = CreateAction.model_validate({"kind": "create", "brief": "x", "source": "my_text",
                                          "keep_wording": True, "my_text": retyped})
    assert exact_copies(state, [action], [])[0]["my_text"] == "Перший рядок.\nДругий рядок — без змін!"
    changed = {"kind": "create", "brief": "x", "source": "my_text", "keep_wording": True,
               "my_text": "Перший рядок. Другий рядок - без змін!"}
    assert any(code in ("quote_not_found", "text_not_found") for _n, _f, code in _codes(state, [changed]))



# --- fix round E1 and D1 (qa) ----------------------------------------------- #
def test_board_refs_are_pinned_when_the_batch_is_accepted():
    """[A,B,C,D], combine 1+2, then edit "3" (C): after the combine the board is [new,C,D] and "3" would be
    D; pinned at accept time the edit still names C."""
    from app.agents.graph.agent_v2.validate import resolve_board_ref

    state = {"posts": [{"id": i} for i in "ABCD"]}
    pinned = refs.pin_refs(state, [{"kind": "create", "replaces": ["1", "2"], "combine": True},
                                   {"kind": "edit", "targets": ["3"]}, {"kind": "edit", "targets": ["$1"]}])
    assert pinned[0]["replaces"] == ["id:A", "id:B"] and pinned[1]["targets"] == ["id:C"]
    assert pinned[2]["targets"] == ["$1"]                                   # $N stays execution-time
    state["posts"] = [{"id": "new"}, {"id": "C"}, {"id": "D"}]
    assert resolve_board_ref(state, pinned[1]["targets"][0]) == ("C", None)
    # A calendar post already on the board is that board post; one off it stays a cal: ref.
    state["posts"].append({"id": "b-fri", "saved_draft_id": CAL_ID})
    assert refs.pin_ref(state, f"cal:{CAL_ID}") == "id:b-fri"
    assert refs.pin_ref({"posts": []}, f"cal:{CAL_ID}") == f"cal:{CAL_ID}"


def test_depends_on_compares_the_posts_not_the_ref_texts():
    """"1" and "id:post-a" are one post; so are a board post and its calendar draft, and $N and its post."""
    state = {"posts": [{"id": "post-a", "saved_draft_id": CAL_ID}, {"id": "n1"}]}
    assert executor.depends_on({"kind": "publish", "target": "id:post-a"},
                               [{"kind": "edit", "targets": ["1"]}], {}, state) == [1]
    assert executor.depends_on({"kind": "schedule", "targets": [f"cal:{CAL_ID}"], "op": "schedule"},
                               [{"kind": "image", "target": "id:post-a"}], {}, state) == [1]
    assert executor.depends_on({"kind": "publish", "target": "id:n1"},
                               [{"kind": "create"}, {"kind": "edit", "targets": ["$1"]}], {1: ["n1"]}, state) == [2]
    assert executor.depends_on({"kind": "publish", "target": "2"}, [{"kind": "edit", "targets": ["1"]}], {},
                               state) == []


def test_an_action_is_ok_only_when_every_op_it_asked_ended_ok():
    """A helper ``opened`` result is no success, and an account added on one network while another is asked
    is not ok; the refused posts are named for the actions after."""
    from app.agents.graph.agent_v2.calendar_adapters import judged

    opened = {"op": "open", "ok": True, "code": "opened", "post_id": CAL_ID, "session_post_id": "b1"}
    refused = {"op": "set_settings", "ok": False, "code": "settings_invalid", "post_id": CAL_ID,
               "session_post_id": "b1"}
    assert judged([opened, refused]) == (False, ["id:b1", f"cal:{CAL_ID}"])
    added = {"op": "set_accounts", "ok": True, "code": "accounts_set", "session_post_id": "p1"}
    asked = {"op": "set_accounts", "ok": False, "code": "needs_account", "session_post_id": "p1"}
    assert judged([added, asked]) == (False, ["id:p1"])
    assert judged([opened]) == (False, [])
    assert judged([added]) == (True, [])


async def test_run_schedule_plan_is_not_ok_with_a_partial_accounts_change(monkeypatch):
    from app.agents.graph.agent_v2.calendar_adapters import run_schedule_plan
    from app.agents.graph.pipeline.schedule_ops import TURN_ACTIONS_KEY

    async def apply(ctx, plan):
        ctx.state[TURN_ACTIONS_KEY] = [
            {"op": "set_accounts", "ok": True, "code": "accounts_set", "session_post_id": "p1"},
            {"op": "set_accounts", "ok": False, "code": "needs_account", "session_post_id": "p1"}]
        return {"actions": 2}

    async def finalize(ctx, summary):
        return None

    monkeypatch.setattr("app.agents.graph.pipeline.schedule.schedule_apply_node", apply)
    monkeypatch.setattr("app.agents.graph.schedule_finalize.schedule_finalize_node", finalize)
    out = [i async for i in run_schedule_plan(FakeCtx({"posts": [{"id": "p1"}]}), [{"action": "set_accounts"}], [])]
    assert out[-1].ok is False and out[-1].refused == ["id:p1"]


async def test_a_refused_setup_holds_only_its_posts_for_the_send_after_it(monkeypatch):
    """"set the community on posts 1 and 2, then schedule both": refused on post 2, the schedule runs on post
    1 alone and says it skipped one; a publish of post 2 is skipped."""
    from app.agents.graph.agent_v2.executor import SKIPPED_LINE

    seen: list = []

    async def schedule(ctx, action, made=None):
        seen.append((action.op, list(action.targets)))
        if action.op == "set_settings":
            yield ActionResult(ok=False, noop=True, text="Post 2: not set.", refused=["id:p2"])
        else:
            yield ActionResult(ok=True, noop=True, text="Scheduled post 1.")

    async def publish(ctx, action, made=None):
        seen.append(("publish", action.target))
        yield ActionResult(ok=True, noop=True, text="Publish?")

    monkeypatch.setitem(executor.ADAPTERS, "schedule", schedule)
    monkeypatch.setitem(executor.ADAPTERS, "publish", publish)
    monkeypatch.setattr("app.agents.graph.reply_language.localize_reply", _english)
    setting = [{"key": "community_id", "value": "null", "value_quote": "x"}]
    state = _batch_state([
        {"kind": "schedule", "op": "set_settings", "targets": ["id:p1", "id:p2"], "settings": setting},
        {"kind": "schedule", "op": "schedule", "targets": ["id:p1", "id:p2"], "at": "2026-12-04T10:00"},
        {"kind": "publish", "target": "id:p2"}], posts=[{"id": "p1"}, {"id": "p2"}])
    await _run(state)
    assert seen == [("set_settings", ["id:p1", "id:p2"]), ("schedule", ["id:p1"])]
    done = state[executor.LEDGER_KEY]["done"]
    assert done["2"]["text"] == f"Scheduled post 1.\n\n{SKIPPED_LINE}" and done["3"]["code"] == "dependency_failed"


@pytest.mark.parametrize("code, said", [("credit_limit", False), ("failed", True)])
async def test_a_step_after_one_refused_for_credits_adds_no_skipped_line(monkeypatch, code, said):
    """The refusal says why; "it needed the step before it" under it is noise."""
    from app.agents.graph.agent_v2.executor import SKIPPED_LINE

    async def create(ctx, action, made=None):
        yield ActionResult(ok=False, noop=True, text="Refused.", code=code)

    monkeypatch.setitem(executor.ADAPTERS, "create", create)
    monkeypatch.setattr("app.agents.graph.reply_language.localize_reply", _english)
    state = _batch_state([{"kind": "create", "brief": "x"},
                          {"kind": "schedule", "op": "schedule", "targets": ["$1"], "at": "2026-12-04T10:00"}])
    await _run(state)
    second = state[executor.LEDGER_KEY]["done"]["2"]
    assert (second["code"], second["text"]) == ("dependency_failed", SKIPPED_LINE if said else "")


async def test_an_undo_of_named_posts_takes_back_each_ones_own_change(monkeypatch):
    """"undo post 2" passes post 2 to restore_last, never a global undo; an undo naming none is global; a
    calendar post is refused."""
    from app.agents.graph.agent_v2.actions import ManageAction
    from app.agents.graph.agent_v2.calendar_adapters import UNDO_OFF_BOARD_LINE, run_manage

    planned: list = []

    async def apply(ctx, plan):
        planned.append(plan["operations"])
        return {"done": 1, "failed": 0, "kind": "restore_last"}

    async def finalize(ctx, summary):
        return None

    monkeypatch.setattr("app.agents.graph.pipeline.manage.manage_apply_node", apply)
    monkeypatch.setattr("app.agents.graph.manage_finalize.manage_finalize_node", finalize)
    ctx = FakeCtx({"posts": [{"id": "p1"}, {"id": "p2"}]})
    for targets in (["id:p2"], []):
        action = ManageAction.model_validate({"kind": "manage", "op": "undo", "targets": targets})
        out = [i async for i in run_manage(ctx, action, {})]
        assert out[-1].ok is True
    assert planned == [[{"action": "restore_last", "post_id": "p2"}], [{"action": "restore_last"}]]
    action = ManageAction.model_validate({"kind": "manage", "op": "undo", "targets": [f"cal:{CAL_ID}"]})
    out = [i async for i in run_manage(ctx, action, {})]
    assert (out[-1].ok, out[-1].text, out[-1].code) == (False, UNDO_OFF_BOARD_LINE, "unsupported")


@pytest.mark.parametrize("language, head", [("Ukrainian", "Видалити пости назавжди можете лише ви"),
                                            ("English", "Only you can delete posts permanently")])
async def test_a_delete_forever_is_answered_with_where_the_user_does_it_and_archives_nothing(monkeypatch, language,
                                                                                            head):
    """v2 had no op for "delete post 2 forever" and offered an archive saying it can't; the typed op is
    today's delete-forever answer (manage_finalize's forever line, the reply's language, the Archive link), no
    post touched, no card, whichever post it names — and it needs no target."""
    from app.agents.graph import manage_finalize
    from app.agents.graph.agent_v2.actions import ManageAction
    from app.agents.graph.agent_v2.calendar_adapters import run_manage
    from app.agents.shared.constants import ARCHIVE_OFFER_KEY, NO_REWRITE_KEY

    async def no_apply(ctx, plan):
        raise AssertionError("delete_forever runs no manage op")

    async def fill(state, text, verbatim=None, model_written=False):  # no translation call: slots filled as is
        for slot, value in (verbatim or {}).items():
            text = text.replace(slot, value)
        return text

    monkeypatch.setattr("app.agents.graph.pipeline.manage.manage_apply_node", no_apply)
    monkeypatch.setattr(manage_finalize, "localize_reply", fill)
    posts = [{"id": "p1", "post": "one"}, {"id": "p2", "post": "two"}]
    for targets in (["2"], [f"cal:{CAL_ID}"], []):
        state = {"posts": list(posts), "_reply_language": language, NO_REWRITE_KEY: True}
        action = ManageAction.model_validate({"kind": "manage", "op": "delete_forever", "targets": targets})
        out = [i async for i in run_manage(FakeCtx(state), action, {})]
        result = out[-1]
        assert result.ok and result.noop and result.text.startswith(head) and "](/" in result.text
        assert not state.get(ARCHIVE_OFFER_KEY) and state["posts"] == posts
    assert _codes({"posts": posts}, [{"kind": "manage", "op": "delete_forever"}]) == []


def test_a_rescue_folds_the_ledger_with_the_running_actions_setup_rows():
    """A Stop after a setup action and during a later one keeps the done action's undo (the ledger) with the
    running one's rows, each delivery once; a ledger of another turn is not this one's."""
    from app.agents.graph.pipeline.setup_undo import TURN_SETUP_UNDO_KEY
    from app.agents.shared.constants import TURN_RECORD_KEY

    gone = {"connection_id": "x1", "scheduled_at": "2026-12-04T10:00:00Z", "mode": "auto"}
    first = {"post_id": "p1", "before": {"community_id": None}, "cancelled": [gone]}
    state = {TURN_RECORD_KEY: {"task_id": "t1"},
             executor.LEDGER_KEY: {"turn": "t1", "done": {"1": {"ok": True}}, "setup": [first]},
             TURN_SETUP_UNDO_KEY: [{"post_id": "p1", "before": {"community_id": "9"}, "cancelled": [gone]},
                                   {"post_id": "p2", "before": {"reply_settings": None}, "cancelled": []}]}
    rows = executor.stopped_setup(state)
    assert rows == [first, {"post_id": "p2", "before": {"reply_settings": None}, "cancelled": []}]
    assert executor.stopped_setup({**state, TURN_RECORD_KEY: {"task_id": "t2"}}) == []


async def test_a_failed_link_is_free_only_when_nothing_else_was_read():
    """An unreadable link beside a question the agent read data for bills the turn."""
    from types import SimpleNamespace

    from app.agents.graph.pipeline.link_prefetch import LINK_READ_FAILED_KEY

    def event(name):
        return SimpleNamespace(invocation_id="i1", get_function_calls=lambda: [SimpleNamespace(name=name)])

    for calls, free in (([], True), (["apply_actions"], True), (["get_analytics"], False)):
        state = {"posts": [], "_noop": False, LINK_READ_FAILED_KEY: {"url": "https://youtu.be/x"}}
        ctx = FakeCtx(state, invocation_id="i1")
        ctx.session = SimpleNamespace(events=[event(n) for n in calls])
        [e async for e in executor.executor_node(ctx, None)]
        assert state["_noop"] is free, calls


def test_an_edit_of_a_calendar_post_opened_this_turn_is_undone_in_place():
    """qa D1: the opened draft is a post the user had: its undo restores its text, never offers to archive it."""
    from app.agents.tools.post_undo import LAST_CHANGE_KEY, OPENED_TO_CHANGE, change_delta

    posts = [{"id": "b4", "post": "shorter", OPENED_TO_CHANGE: True, "saved_draft_id": CAL_ID}]
    archived = [{"id": "v1", "original_post_id": "b4", "post": "the long text"}]
    record = change_delta({"posts": [], "archived_posts": []}, posts, archived)[LAST_CHANGE_KEY]
    assert record["added"] == [] and record["edited"] == [{"post_id": "b4", "version_id": "v1"}]
    # A new post of the turn is still an added one.
    record = change_delta({"posts": [], "archived_posts": []}, [{"id": "n1"}], [])[LAST_CHANGE_KEY]
    assert record["added"] == ["n1"]


async def test_opening_a_calendar_post_marks_it_a_post_the_user_had(monkeypatch):
    from app.agents.tools.post_undo import OPENED_TO_CHANGE

    monkeypatch.setattr(refs, "_open", lambda user_id, state, post_id: {"id": "b4", "saved_draft_id": CAL_ID})
    state = {"_user_id": "u1", "posts": []}
    assert (await refs.resolve(state, [f"cal:{CAL_ID}"], {}, on_board=True)).board == ["b4"]
    assert state["posts"][0][OPENED_TO_CHANGE] is True


def test_part_ops_run_in_order_and_renumber_to_the_thread_as_it_stood():
    """qa D1: "swap parts 2 and 3, replace part 4 with my words, delete part 5" on a 5-part thread."""
    from app.agents.graph.agent_v2.actions import PartOp
    from app.agents.graph.agent_v2.edit_adapters import PartsError, part_ops

    ops = [PartOp(op="reorder", order=[1, 3, 2, 4, 5]), PartOp(op="edit", part=4, text="Mine.", their_words=True),
           PartOp(op="remove", part=5)]
    planned, theirs = part_ops(ops, 5)
    assert planned == [{"action": "edit", "index": 4, "content": "Mine."}, {"action": "remove", "index": 5},
                       {"action": "reorder", "order": [1, 3, 2, 4]}]
    assert theirs == [4]
    # Numbers as the ops before left them: remove 2, then "part 2" is the old part 3.
    planned, _ = part_ops([PartOp(op="remove", part=2), PartOp(op="edit", part=2, text="New three")], 4)
    assert planned == [{"action": "edit", "index": 3, "content": "New three"}, {"action": "remove", "index": 2}]
    # Adds land at their slots among the kept parts, the highest first.
    planned, _ = part_ops([PartOp(op="add", at=2, text="A"), PartOp(op="add", at=3, text="B"),
                           PartOp(op="add", text="Z")], 2)
    assert planned == [{"action": "add", "position": 3, "content": "Z"},
                       {"action": "add", "position": 2, "content": "B"},
                       {"action": "add", "position": 2, "content": "A"}]
    with pytest.raises(PartsError) as exc:
        part_ops([PartOp(op="remove", part=5), PartOp(op="remove", part=5)], 5)
    assert (exc.value.code, exc.value.step) == ("no_such_part", 2)
    with pytest.raises(PartsError) as exc:
        part_ops([PartOp(op="reorder", order=[2, 1, 3]), PartOp(op="add", at=1, text="x")], 3)
    assert exc.value.code == "parts_order"


def test_a_part_in_the_users_words_is_checked_and_kept_exactly():
    message = "заміни частину 4 на «Protect one block — every day.»"
    thread = {"id": "p1", "post": "A", "parts": ["A", "B", "C", "D", "E"]}
    state = {"_turn_message": message, "posts": [thread]}
    ok = {"kind": "thread", "target": "1",
          "ops": [{"op": "edit", "part": 4, "text": "Protect one block — every day.", "their_words": True}]}
    assert _codes(state, [ok]) == []
    retyped = {**ok, "ops": [{**ok["ops"][0], "text": "Protect one block - every day."}]}
    assert "part_not_theirs" in {c for _n, _f, c in _codes(state, [retyped])}
    batch = Batch.model_validate({"actions": [ok]})
    assert exact_copies(state, batch.actions, [])[0]["ops"][0]["text"] == "Protect one block — every day."


def test_the_kept_words_check_lets_the_users_own_part_replace_the_old_one():
    from app.agents.graph.pipeline.thread_kept_words import THEIR_PARTS_KEY, changed_words
    from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan, ThreadOperation

    state = {"posts": [{"id": "p1", "post": "A", "parts": ["Alpha one", "Beta two", "Gamma three"]}]}
    plan = ThreadEditPlan(operations=[ThreadOperation(action="edit", post_id="p1", index=2, content="Mine now")])
    assert changed_words(state, plan) == {"p1": ["beta", "two"]}
    assert changed_words({**state, THEIR_PARTS_KEY: {"p1": [2]}}, plan) == {}


def test_a_split_that_keeps_the_part_whole_and_adds_its_words_again_is_refused():
    """qa D1: "split post 1 into 3 parts" added copies of its end and left part 1 whole."""
    text = "Deep work needs a block. Guard your mornings from meetings. End each day with a plan."
    state = {"_turn_message": "split post 1 into 3 parts without rewriting", "posts": [{"id": "p1", "post": text}]}
    copies = {"kind": "thread", "target": "1", "ops": [
        {"op": "add", "text": "Guard your mornings from meetings."}, {"op": "add", "text": "End each day with a plan."}]}
    assert "split_repeats" in {c for _n, _f, c in _codes(state, [copies])}
    split = {"kind": "thread", "target": "1", "ops": [{"op": "edit", "part": 1, "text": "Deep work needs a block."},
                                                      *copies["ops"]]}
    assert _codes(state, [split]) == []


def test_a_v2_copy_of_the_users_text_counts_only_their_span_as_kept_words():
    """Walk: "…" after the user's text was named as words left out."""
    from app.agents.graph.pipeline.kept_words import THEIR_SPAN_KEY, kept_words_left_out
    from app.agents.graph.pipeline.schemas import PostPlan

    message = "Збережи мій текст дослівно: Deep work matters most today. і заплануй його на 5 грудня о 9"
    plan = PostPlan(sub_mode="FROM_TEXT", brief="", source_text="Deep work matters most today.", keep_wording=True,
                    keep_wording_quote="дослівно")
    state = {"_turn_message": message}
    assert "заплануй" in kept_words_left_out(state, plan, [])                # today's rule, v1 unchanged
    assert kept_words_left_out({**state, THEIR_SPAN_KEY: True}, plan, []) == []


def test_a_board_set_on_a_pinterest_post_is_named_by_its_title():
    """Walk: the confirmation named the board's id."""
    from app.agents.graph.pipeline import schedule_settings as specs
    from app.agents.graph.pipeline.schedule_settings_ops import settings_line
    from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY

    state = {CONNECTED_ACCOUNTS_KEY: [{"id": "p1", "platform": "pinterest", "username": "pins"}],
             specs.ACCOUNT_CHOICES_KEY: {"p1": [{"value": "9876543210", "label": "Recipes"}]}}
    result = {"op": "set_settings", "code": "setting_set", "board_n": 1, "connection_ids": ["p1"],
              "params": {"key": "board_id", "network": "pinterest", "value": "9876543210"}}
    from app.agents.graph.reply_language import quoted

    line = settings_line(state, result, False)
    assert quoted("Recipes") in line and "9876543210" not in line  # code-quoted: never translated (11-29 audit)


def test_a_thread_change_that_only_moved_words_is_said_as_a_split():
    """qa D1: a split kept every word and was said as "rewrote part 1"."""
    from app.agents.graph.agent_v2.edit_adapters import said_as_split
    from app.agents.graph.pipeline.last_created import TURN_DONE_KEY

    before = ["Deep work needs a block. Guard your mornings. End with a plan."]
    done = [{"kind": "updated", "post_id": "p1", "change": "added 2 parts, rewrote part 1"}]
    split = {"posts": [{"id": "p1", "post": "Deep work needs a block.",
                        "parts": ["Deep work needs a block.", "Guard your mornings.", "End with a plan."]}],
             TURN_DONE_KEY: list(done)}
    said_as_split(split, "p1", before)
    assert split[TURN_DONE_KEY][0]["change"] == "split into 3 parts"
    reworded = {"posts": [{"id": "p1", "post": "Deep work needs time.",
                           "parts": ["Deep work needs time.", "Guard your mornings.", "End with a plan."]}],
                TURN_DONE_KEY: list(done)}
    said_as_split(reworded, "p1", before)
    assert reworded[TURN_DONE_KEY] == done


# --- v1 capabilities v2 lacked (audit) ------------------------------------------------ #
@pytest.fixture
def chat_photos(monkeypatch):
    from app.agents.graph.pipeline import photo_notes

    monkeypatch.setattr(photo_notes, "live_entries", lambda state: [{"n": 1}, {"n": 3}])


def test_an_edit_puts_a_chat_photo_on_one_post_with_no_text_change(chat_photos):
    """A user's chat: "…" — v2 had no way to put a chat photo on a post."""
    state = {"_turn_message": "прикріпи фото 3 до поста 2", "posts": [{"id": "p1"}, {"id": "p2"}]}
    attach = {"kind": "edit", "targets": ["2"], "photos": [3]}
    assert _codes(state, [attach]) == []
    assert ("media_one_post" in {c for _n, _f, c in _codes(state, [{**attach, "targets": ["1", "2"]}])})
    assert ("no_such_photo" in {c for _n, _f, c in _codes(state, [{**attach, "photos": [7]}])})
    assert ("needs_instruction" in {c for _n, _f, c in _codes(state, [{"kind": "edit", "targets": ["2"]}])})
    assert _codes(state, [{"kind": "edit", "targets": ["2"], "mode": "translate", "language": "Hindi"}]) == []
    assert ("needs_instruction" in {c for _n, _f, c in _codes(state, [
        {"kind": "edit", "targets": ["2"], "mode": "translate"}])})
    plan = edit_plan(EditAction.model_validate(attach), ["p2"], {"referenced_position": 2, "photos_add": [3],
                                                                 "photo_to_post": True})
    assert plan["operations"] == [] and plan["photos_add"] == [3] and plan["referenced_position"] == 2


def test_media_for_one_network_of_a_post_on_several_is_refused(chat_photos):
    """"remove the video for Threads, put the photo there" took X's video away too — a post's media
    goes to all its accounts, so the agent is told to give Threads its own post."""
    accounts = [{"id": "00000000-0000-0000-0000-0000000000a1", "platform": "x"}, {"id": "00000000-0000-0000-0000-0000000000b2", "platform": "threads"}]
    state = {"_turn_message": "для тредс постав фото 1", "_connected_accounts": accounts,
             "posts": [{"id": "p1", "social_connection_id": "00000000-0000-0000-0000-0000000000a1", "accounts_set": True,
                        "per_connection_settings": {"00000000-0000-0000-0000-0000000000b2": {"target": True}}},
                       {"id": "p2", "social_connection_id": "00000000-0000-0000-0000-0000000000b2", "accounts_set": True}]}
    edit = {"kind": "edit", "photos": [1], "photos_replace": True, "network": "threads"}
    assert "media_per_network" in {c for _n, _f, c in _codes(state, [{**edit, "targets": ["1"]}])}
    assert "media_per_network" not in {c for _n, _f, c in _codes(state, [{**edit, "targets": ["2"]}])}
    assert "media_per_network" not in {c for _n, _f, c in _codes(state, [{**edit, "targets": ["1"],
                                                                         "network": ""}])}


def test_media_ids_from_get_post_setup_become_todays_numbers(monkeypatch):
    from app.agents.graph.agent_v2.edit_adapters import media_fields
    from app.agents.graph.pipeline import post_library, post_media

    state = {"posts": [{"id": "p1"}, {"id": "p2"}],
             post_media.POST_MEDIA_KEY: {"p2": [{"id": "m1"}, {"id": "m2"}]},
             post_library.LIBRARY_KEY: [{"id": "f1"}, {"id": "f2"}, {"id": "f3"}]}
    action = EditAction.model_validate({"kind": "edit", "targets": ["2"], "remove_media": ["m2", "gone"],
                                        "library_file": "f3", "alt_for": "m1", "alt_text": "a red bike"})
    fields = media_fields(state, action, "p2")
    assert fields["referenced_position"] == 2 and fields["library_add"] == 3
    assert fields["media_remove"] == [2, 3]                       # an id no list holds: past its end, refused
    assert fields["alt_text_for"] == 1 and fields["alt_text_value"] == "a red bike"
    every = media_fields(state, EditAction.model_validate({"kind": "edit", "targets": ["2"], "alt_for": "all"}), "p2")
    assert every["alt_text_for"] == -1 and every["library_add"] == 0 and every["photos_add"] == []


def test_dictated_alt_text_must_be_the_users_words(chat_photos):
    state = {"_turn_message": "опис картинки: червоний велосипед біля моря", "posts": [{"id": "p1"}]}
    ok = {"kind": "edit", "targets": ["1"], "alt_for": "all", "alt_text": "червоний велосипед біля моря"}
    assert _codes(state, [ok]) == []
    assert "alt_not_theirs" in {c for _n, _f, c in _codes(state, [{**ok, "alt_text": "a red bike by the sea"}])}


def test_fix_retry_duplicate_and_shared_text_are_todays_schedule_ops():
    def ops(**fields):
        return schedule_ops(ScheduleAction.model_validate({"kind": "schedule", "targets": ["1"], **fields}),
                            refs.Targets(board=["p1"]))

    assert [o["action"] for o in ops(op="fix_issues")] == ["fix_issues"]
    assert ops(op="retry")[0]["action"] == "retry" and "at_local" not in ops(op="retry")[0]
    timed = ops(op="duplicate", at="2026-12-01T09:00")[0]
    assert (timed["action"], timed["at_local"], timed["at_quote"]) == ("duplicate", "2026-12-01T09:00",
                                                                     AGENT_READ)
    shared = ops(op="use_shared_text", accounts=["x1"], accounts_quote="на X")[0]
    assert shared["action"] == "use_shared_text" and shared["connection_ids"] == ["x1"]


def test_a_settings_change_says_what_it_sets():
    from app.agents.graph.agent_v2.actions import ManageAction
    from app.agents.graph.agent_v2.calendar_adapters import settings_op

    state = {"_turn_message": "запам'ятай: пиши без емодзі", "posts": []}
    asked = {"kind": "manage", "op": "set_instructions", "section": "writer", "text": "Write with no emoji."}
    assert _codes(state, [asked]) == []
    assert "needs_settings_text" in {c for _n, _f, c in _codes(state, [{**asked, "text": ""}])}
    assert "needs_on_off" in {c for _n, _f, c in _codes(state, [{"kind": "manage", "op": "set_voice"}])}
    op = settings_op(ManageAction.model_validate({**asked, "account": " x1 "}))
    assert (op["action"], op["section"], op["new_content"], op["account"]) == (
        "set_instructions", "writer", "Write with no emoji.", "x1")


def test_a_picture_with_no_post_goes_into_the_chat_with_the_model_named(chat_photos):
    from app.agents.graph.agent_v2.actions import ImageAction
    from app.agents.graph.agent_v2.calendar_adapters import image_plan

    state = {"_turn_message": "намалюй кота через Grok", "posts": [{"id": "p1"}]}
    draw = {"kind": "image", "prompt": "A cat on a windowsill.", "quote": "намалюй кота", "model": "grok",
            "model_quote": "через Grok", "example_photos": [3]}
    assert _codes(state, [draw]) == []
    plan = image_plan(state, ImageAction.model_validate(draw), "")["images"][0]
    assert (plan["target"], plan["target_post"], plan["model"], plan["example_photos"]) == ("chat", None, "grok", [3])
    on_post = image_plan(state, ImageAction.model_validate({**draw, "target": "1"}), "p1")["images"][0]
    assert (on_post["target"], on_post["target_post"], on_post["place_named"]) == ("post", 1, True)


def _image_cards(state, post_id="", **fields):
    """The cards code draws for an image action resolved to ``post_id``."""
    from app.agents.graph.agent_v2.actions import ImageAction
    from app.agents.graph.agent_v2.calendar_adapters import image_plan
    from app.agents.graph.pipeline.image_planner import ImagePlan, offer_cards

    action = ImageAction.model_validate({"kind": "image", "prompt": "A lighthouse.", "quote": "draw it", **fields})
    cards, _lines = offer_cards(state, ImagePlan.model_validate(image_plan(state, action, post_id)))
    return cards


def _image_state(posts=("a",), where=None, **extra):
    from app.agents.shared.constants import TURN_IMAGE_DEFAULTS_KEY

    return {"posts": [{"id": p, "post": f"Post {p}."} for p in posts], "_turn_message": "draw it",
            TURN_IMAGE_DEFAULTS_KEY: {"model": None, "aspect": None, "target": where}, **extra}


def test_a_chat_only_picture_stays_in_the_chat_whatever_the_board_or_the_where_pick_says():
    """"a standalone image only; do not attach it to the post" went on the only post."""
    chat = {"kind": "chat"}
    where_b = {"kind": "post", "post_id": "b"}
    for state in (_image_state(), _image_state(selected_post_id="a"), _image_state(("a", "b"), where_b)):
        [card] = _image_cards(state, chat_only=True)
        assert card["target"] == chat and card.get("session_post_id") is None
    # A target beside it loses (the batch is not refused): the picture is for no post.
    from app.agents.graph.agent_v2.actions import ImageAction

    both = ImageAction.model_validate({"kind": "image", "prompt": "x", "quote": "x", "target": "1", "part": 2, "chat_only": True})
    assert (both.targets, both.part) == ([], 0)
    [card] = _image_cards(_image_state(), "a", chat_only=True)
    assert card["target"] == chat


def test_a_background_is_drawn_as_the_ready_made_ones_are_from_words_only():
    """A asked in the chat came out as a picture with the logo (drawn from the logo photo) and an empty frame."""
    from app.agents.graph.agent_v2.actions import ImageAction

    asked = {"kind": "image", "background": True, "quote": "x", "targets": ["1"], "part": 2, "from_photos": [1],
             "example_photos": [2], "aspect": "1:1", "prompt": "smooth lemon yellow to black gradient, logo in the corner"}
    made = ImageAction.model_validate(asked)
    assert made.chat_only and made.aspect == "16:9" and made.fresh and made.replace == 0
    assert (made.targets, made.part, made.from_photos, made.example_photos, made.from_images) == ([], 0, [], [], [])
    assert made.prompt.startswith("A clean abstract background to place a screenshot on: smooth lemon")
    assert made.prompt.endswith("No text, no letters, no logos, no devices, no frames, no people.")
    # Validated again (a retry): the words are wrapped once.
    assert ImageAction.model_validate({**asked, "prompt": made.prompt}).prompt == made.prompt


def test_a_picture_with_no_place_goes_where_the_user_picked_else_by_the_usual_rule():
    on_a = {"kind": "post", "session_post_id": "a"}
    assert _image_cards(_image_state())[0]["target"] == on_a
    assert _image_cards(_image_state(where={"kind": "chat", "post_id": None}))[0]["target"] == {"kind": "chat"}
    assert _image_cards(_image_state(("a", "b"), {"kind": "post", "post_id": "b"}))[0]["target"]["session_post_id"] == "b"
    assert _image_cards(_image_state(("a", "b")))[0]["target"] == {"kind": "chat"}
    # A named post still wins over Where = chat.
    assert _image_cards(_image_state(where={"kind": "chat", "post_id": None}), "a", target="1")[0]["target"] == on_a


def test_a_chat_only_rework_of_a_posts_image_starts_from_it_and_replaces_nothing():
    from app.agents.graph.pipeline import post_media

    img = {"id": "m1", "type": "image", "url": "https://cdn.test/m1.jpg", "chat_id": None, "prompt": None}
    state = _image_state(**{post_media.POST_MEDIA_KEY: {"a": [img]}})
    [card] = _image_cards(state, "a", target="1", replace=1, chat_only=True)
    assert card["target"] == {"kind": "chat"} and card.get("replace_media_id") is None
    assert [r["id"] for r in card["references"]] == ["m1"]
    [card] = _image_cards(state, "a", target="1", replace=1)
    assert (card["target"]["session_post_id"], card["replace_media_id"]) == ("a", "m1")


@pytest.mark.parametrize("fields, opened", [({"target": "1", "chat_only": True}, False),
                                            ({"target": "1", "replace": 1, "part": 2, "chat_only": True}, True)])
def test_a_chat_only_pictures_result_is_its_chat_photo_and_holds_no_part(monkeypatch, fields, opened):
    """Its success is the photo the chat gained: the post it was made from never moves; no part is put on."""
    import asyncio
    from types import SimpleNamespace

    from app.agents.graph.agent_v2 import calendar_adapters as adapters
    from app.agents.graph.agent_v2.actions import ImageAction
    from app.agents.graph.pipeline import photo_notes, post_media

    entries, plans, parts, read = [], [], [], []

    async def step(_node, ctx, plan, final):
        plans.append(plan["images"][0])
        parts.append(ctx.state[post_media.MEDIA_PART_KEY])
        entries.append({"n": 1})
        final.message = "Made it."
        return
        yield

    async def load(_state):
        read.append(True)

    async def resolved(_state, _refs, _made, on_board):
        return SimpleNamespace(code="", board=["a"])

    monkeypatch.setattr(adapters, "run_step", step)
    monkeypatch.setattr(adapters, "resolve", resolved if opened else None)
    monkeypatch.setattr(post_media, "load", load)
    monkeypatch.setattr(photo_notes, "live_entries", lambda _state: entries)
    action = ImageAction.model_validate({"kind": "image", "prompt": "x", "quote": "x", **fields})

    async def go():
        return [r async for r in adapters.run_image(SimpleNamespace(state=_image_state()), action, {})]

    [result] = asyncio.run(go())
    assert result.ok and result.text == "Made it."
    assert (plans[0]["target"], plans[0]["place_named"], parts) == ("chat", True, [1])
    assert result.photos == [1]  # the photo it drew: a later video of the batch starts on it


def test_a_post_for_each_photo_is_todays_photos_one_each():
    from app.agents.graph.agent_v2.adapters import post_plan

    def plan(**fields):
        return post_plan({}, CreateAction.model_validate({"kind": "create", "brief": "my trip", **fields}))

    each = plan(photos=[1, 3], photos_each=True, count=2, count_quote="2 пости, по фото на кожен")
    assert (each["photos"], each["photos_one_each"], each["count"]) == ([1, 3], True, 2)
    assert plan(photos=[1, 3])["photos_one_each"] is False            # one post with both
    assert plan(photos=[1], photos_each=True)["photos_one_each"] is False


def test_a_redo_of_every_board_post_needs_no_count_words():
    """The Recreate button ("Recreate all posts"): its count is never refused for words."""
    state = {"_turn_message": "Recreate all posts", "posts": [{"id": "p1"}, {"id": "p2"}, {"id": "p3"}]}
    redo = {"kind": "create", "brief": "recreate", "count": 3, "replaces": ["1", "2", "3"]}
    assert _codes(state, [redo]) == []


def test_an_edit_receipt_never_says_the_users_words_back_and_says_the_length_instead():
    """A user's walk: "…" -> "…" (the note echoed)."""
    from app.agents.graph.agent_v2.edit_adapters import said_by_length
    from app.agents.graph.pipeline.last_created import TURN_DONE_KEY

    echo = EditAction.model_validate({"kind": "edit", "targets": ["1"], "mode": "rewrite",
                                      "instruction": "Rewrite the post.", "note": "переписати всі пости"})
    assert edit_plan(echo, ["p1"])["operations"][0]["change_note"] == ""

    state = {"posts": [{"id": "p1", "post": "x" * 276}, {"id": "p2", "post": "z" * 100},
                       {"id": "p3", "post": "a", "parts": ["a", "b"]}],
             "_pending_update:p1": {"post_id": "p1", "content": "y" * 243},
             "_pending_update:p3": {"post_id": "p3", "content": "aa", "parts": ["aa", "b"]}}
    state[TURN_DONE_KEY] = [{"kind": "updated", "post_id": "p1", "change": ""},
                            {"kind": "updated", "post_id": "p2", "change": "now 90 characters (was 100)"},
                            {"kind": "updated", "post_id": "p3", "change": ""},
                            {"kind": "translated", "post_id": "n1", "source_id": "p2", "language": "uk"}]
    said_by_length(state, {"p1": 276, "p2": 100, "p3": None})
    assert [e.get("change") for e in state[TURN_DONE_KEY]] == [
        "now 243 characters (was 276)", "now 90 characters (was 100)", "", None]


async def test_a_board_recreate_hands_its_new_posts_on_for_dollar_refs(monkeypatch):
    """The Recreate button's board keeps no created batch (dispatch): the action still names its new posts."""
    from app.agents.graph import finalize
    from app.agents.graph.agent_v2 import adapters
    from app.agents.graph.pipeline import create_place, dispatch, image_draw

    def writers(ctx, plan):
        ctx.state["_pending_post:n2"] = {"id": "n2", "planned_ordinal": 1}
        ctx.state["_pending_post:n1"] = {"id": "n1", "planned_ordinal": 0}
        return {"created": 2}

    monkeypatch.setattr(dispatch, "create_dispatch_node", writers)
    monkeypatch.setattr(create_place, "create_place_node", lambda ctx, out: out)
    monkeypatch.setattr(image_draw, "draw_node", lambda ctx, out: out)
    monkeypatch.setattr(finalize, "create_finalize_node", lambda ctx, out: None)
    state = {"_turn_message": "Recreate all posts", "posts": [{"id": "p1"}, {"id": "p2"}],
             "_pending_post:old": {"id": "old"}}
    action = CreateAction.model_validate({"kind": "create", "brief": "recreate", "count": 2, "replaces": ["1", "2"]})
    results = [r async for r in adapters.run_create(FakeCtx(state), action) if isinstance(r, ActionResult)]
    assert results[-1].post_ids == ["n1", "n2"]


def test_a_create_cannot_take_more_document_text_than_its_writers_read():
    """Round 2: refused with `documents: [1, 2]`, the agent dropped the field — and the writers took this
    message's two documents anyway. The check counts what the writers will read."""
    from app.services.chat_attachments import doc_registry

    state = {"posts": [], "_turn_message": "one post from these", "_turn_meta": {"documents": ["d1", "d2"]},
             doc_registry.DOCUMENTS_KEY: [{"n": 1, "id": "d1", "name": "a.txt", "chars": 70_000},
                                          {"n": 2, "id": "d2", "name": "b.txt", "chars": 70_000}]}
    too_long = ("documents", "documents_too_long")
    for named in ([1, 2], []):
        assert too_long in {(f, c) for _n, f, c in _codes(state, [{"kind": "create", "brief": "x", "documents": named}])}
    assert _codes(state, [{"kind": "create", "brief": "x", "documents": [1]},
                          {"kind": "create", "brief": "y", "documents": [2]}]) == []


def test_the_translate_buttons_copies_are_answered_by_code():
    """The agent said the post was already in one of the languages, above the copy code made in it."""
    from app.agents.graph.agent_v2.executor import answered_by_code

    state = {"_turn_button_intent": "translate", "_turn_button_translate_languages": ["English", "Hindi"]}
    translate = EditAction(kind="edit", targets=["1"], mode="translate", language="English")
    assert answered_by_code(translate, state)
    assert not answered_by_code(translate, {**state, "selected_post_id": "p1"})
    assert not answered_by_code(translate, {**state, "_turn_button_intent": None})
    assert not answered_by_code(EditAction(kind="edit", targets=["1"], instruction="shorter"), state)


# --- an action on one post, "$N" of several ------------------------------------ #
def _create(count: int = 1, **extra) -> dict:
    return {"kind": "create", "brief": "tea", "count": count, "angles": [f"idea {n}" for n in range(count)]
            if count > 1 else [], **extra}


_ON_ONE = [{"kind": "publish", "target": "$1"},
           {"kind": "thread", "target": "$1", "ops": [{"op": "add", "text": "And one more thing."}]}]


@pytest.mark.parametrize("step", _ON_ONE, ids=lambda s: s["kind"])
def test_a_step_on_one_post_is_refused_on_a_create_of_several(step):
    """The posts were written and billed, then the step said no such post was found."""
    assert (2, "target", "many_posts") in _codes({"posts": []}, [_create(3), step])
    assert not [c for c in _codes({"posts": []}, [_create(1), step]) if c[2].startswith("many_posts")]


def test_a_create_that_combines_and_a_step_on_several_posts_are_left_as_they_are():
    board = {"posts": [{"id": "a", "post": "A"}, {"id": "b", "post": "B"}]}
    combined = {**_create(2), "replaces": ["1", "2"], "combine": True}
    schedule = {"kind": "schedule", "op": "schedule", "targets": ["$1"], "at": "2027-01-20T10:00"}
    for actions in ([combined, _ON_ONE[0]], [_create(3), schedule]):
        assert not [c for c in _codes(board, actions) if c[2].startswith("many_posts")]


@pytest.mark.parametrize("actions, code", [
    ([_create(3), _ON_ONE[0]], "many_posts"),                                      # 3 creates + 3 publishes
    ([_create(5), _ON_ONE[0]], "many_posts_full"),                                 # 10 actions
    ([_create(10), _ON_ONE[0]], "many_posts_full"),
    ([_create(3), _ON_ONE[0], {"kind": "accounts", "mode": "add", "networks": ["x"]}], "many_posts"),
    ([_create(3), *_ON_ONE], "many_posts_full"),                                   # 3 creates + 3 of each step
])
def test_one_create_per_post_is_asked_only_when_it_fits_one_call(actions, code):
    codes = [c for c in _codes({"posts": []}, actions) if c[2].startswith("many_posts")]
    assert codes and {c[2] for c in codes} == {code}
