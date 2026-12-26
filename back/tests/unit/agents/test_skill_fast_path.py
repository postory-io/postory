"""The "Fix & Format" skill's fast path.

The user's own default Fix & Format skill chosen for a turn (a chip or a typed ``/fix-format``)
makes ``agent_entry`` (v2) and ``posts_entry`` (the old graph) ask ONE fast call for a verdict:
the message's text → a new formatted post; a board post → that post formatted; anything else → the
turn goes on to the agent / router. Real database, only the model faked: the verdict
(``post_format.complete``) and the formatter (``post_format._one_call``); a writer run fails the test.
"""

from __future__ import annotations

import asyncio

import pytest

from app.agents.graph import format_turn, skill_format
from app.agents.graph.agent_v2 import nodes as v2_nodes
from app.agents.graph import posts_workflow
from app.agents.shared.turn_skills import ACTIVE_SKILLS_KEY, SKILLS_USED_LOG_KEY, TURN_SKILLS_KEY, skill_entry
from app.models.assistant_request import AssistantRequest
from app.plans import CREDIT_COST_POST_ASSISTANT
from app.services import post_format
from app.services.skills import list_user_skills
from tests.factories import make_credit_purchase, make_user, make_x_connection
from tests.factories.skills import make_skills
from tests.support.fakes.graph import FakeCtx

UPDATED = "2026-11-29T08:00:00+00:00"
MESSY = "i has a typo. and more words here. third sentence"
CLEAN = "I have a typo.\n\nAnd more words here.\n\nThird sentence."

ENTRIES = {"v2": v2_nodes.agent_entry_node, "v1": posts_workflow.posts_entry_node}
#: Each graph's route when the fast path leaves the turn to the model.
ON_ROUTE = {"v2": v2_nodes.AGENT_ROUTE, "v1": "CLASSIFY"}


def _no_writer(*_a, **_k):
    raise AssertionError("no writer may run on the skill's fast path")


@pytest.fixture(autouse=True)
def quiet_entry(monkeypatch):
    monkeypatch.setattr("app.services.sessions.board_view.turn_board", lambda state: {"gone": [], "drafts": {}})
    for module in (v2_nodes, posts_workflow):
        monkeypatch.setattr(module, "start_account_language", lambda ctx: None)
    # Agent v2 reads no link at its entry; the old graph still prefetches one.
    monkeypatch.setattr(posts_workflow, "start_link_prefetch", lambda ctx: None)
    monkeypatch.setattr("app.agents.graph.pipeline.edits.edit_dispatch_node", _no_writer)
    monkeypatch.setattr("app.agents.graph.pipeline.post_runs.run_writer_attempt", _no_writer)


@pytest.fixture()
def model(monkeypatch):
    """``verdicts``: the fast call's answers in order (an exception is raised); ``answers``: the
    formatter's text → formatted text; ``calls``: what each reached."""
    calls: dict = {"verdict": [], "format": []}
    verdicts: list = []
    answers: dict = {}

    async def complete(prompt, *, system, schema, user_id=None, props=None, timers=None, thinking=True):
        assert schema is skill_format.VERDICT_SCHEMA and thinking is False
        calls["verdict"].append(prompt)
        answer = verdicts.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    async def one_call(req, rules, user_id, props=None):
        calls["format"].append(req.post_text)
        return {"reply": "Fixed.", "new_post_text": answers.get(req.post_text)}

    monkeypatch.setattr(post_format, "complete", complete)
    monkeypatch.setattr(post_format, "_one_call", one_call)
    return calls, verdicts, answers


@pytest.fixture()
def user(db):
    funded = make_user(db, plan="free")
    make_credit_purchase(db, funded, credits=int(CREDIT_COST_POST_ASSISTANT * 20))
    db.commit()
    return funded


def _default_skill(db, user):
    return next(s for s in list_user_skills(db, user.id) if s.slug == post_format.POST_FORMAT_SLUG)


def _card(conn, pid, text) -> dict:
    return {"id": pid, "post": text, "parts": None, "social_connection_id": str(conn.id), "accounts_set": True,
            "updated_at": UPDATED, "per_connection_settings": {}}


def _state(user, conn, posts, skills, message, **extra) -> dict:
    return {"_user_id": str(user.id), "_session_id": "s-t262", "_timezone": "UTC",
            "social_connection_id": str(conn.id), "social_connection_platform": conn.platform,
            "_connected_accounts": [{"id": str(conn.id), "platform": conn.platform,
                                     "username": conn.platform_username}],
            "posts": posts, "models": {"slug": "sonnet"}, "_turn_message": message, "_noop": False,
            "_turn": {"task_id": "task-1", "started_at": 1.0},
            TURN_SKILLS_KEY: skills, ACTIVE_SKILLS_KEY: skills, **extra}


def _rows(db, user) -> list:
    db.expire_all()
    return db.query(AssistantRequest).filter(AssistantRequest.user_id == user.id).all()


async def _run(graph, state) -> list:
    return [e async for e in ENTRIES[graph](FakeCtx(state, invocation_id="i1"), None)]


def _texts(events) -> list[str]:
    return [p.text for e in events if e.content for p in e.content.parts or [] if p.text
            and not p.text.startswith("[progress:")]


def _routes(events) -> list:
    return [e.actions.route for e in events if e.actions and e.actions.route]


def _staged(state) -> list[dict]:
    return [v for k, v in state.items() if k.startswith("_pending_post:") and isinstance(v, dict)]


# --- the verdict ------------------------------------------------------------------------------ #
def test_a_verdict_off_the_schema_is_the_agents_turn():
    assert skill_format.parse_verdict("text") == (skill_format.OTHER, [], None, None)
    assert skill_format.parse_verdict({"target": "rewrite"}) == (skill_format.OTHER, [], None, None)
    assert skill_format.parse_verdict({"target": "board_post", "post_refs": [2, 2, True, "3"], "new_text": " ",
                                       "ask": 3}) == (skill_format.BOARD_POST, [2], None, None)


def test_the_ask_is_cut_off_only_where_the_message_starts_or_ends_with_it():
    assert skill_format.own_text("Format this: The museum opens at nine.", "Format this:") == \
        "The museum opens at nine."
    assert skill_format.own_text("The museum opens at nine. pls format", "pls format") == "The museum opens at nine."
    assert skill_format.own_text("The museum opens at nine.", None) == "The museum opens at nine."
    # An ask the model did not copy exactly, or one that is the whole message: the message stays whole.
    assert skill_format.own_text("Format this: Hi there.", "format this") == "Format this: Hi there."
    assert skill_format.own_text("Format this:", "Format this:") == "Format this:"


def test_only_a_chosen_lone_text_skill_is_a_candidate():
    own = {"id": "s1", "kind": "general"}
    assert skill_format.candidate_id({TURN_SKILLS_KEY: [own]}) == "s1"
    assert skill_format.candidate_id({TURN_SKILLS_KEY: [own, {"id": "img", "kind": "image"}]}) == "s1"
    assert skill_format.candidate_id({TURN_SKILLS_KEY: [own, {"id": "s2", "kind": "general"}]}) is None
    assert skill_format.candidate_id({}) is None


# --- message text → a new formatted post ------------------------------------------------------ #
@pytest.mark.db
@pytest.mark.parametrize("graph", ["v2", "v1"])
async def test_a_pasted_text_becomes_one_formatted_post_in_one_model_call(db, user, model, graph):
    calls, verdicts, _answers = model
    x = make_x_connection(db, user)
    skill = _default_skill(db, user)
    db.commit()
    verdicts.append({"target": "message_text", "post_refs": [], "new_text": CLEAN})
    state = _state(user, x, [_card(x, "p1", "Old post.")], [skill_entry(skill)], MESSY)

    events = await _run(graph, state)

    assert _routes(events) == []  # the fast path was the whole turn
    assert len(calls["verdict"]) == 1 and calls["format"] == []  # one model call, no second format
    assert MESSY in calls["verdict"][0] and "Post 1: Old post." in calls["verdict"][0]
    [staged] = _staged(state)
    assert staged["post"] == CLEAN
    assert "post 2" in _texts(events)[-1].lower()
    assert state["_noop"] is True  # the chat turn bills nothing
    [row] = _rows(db, user)
    assert (row.status, float(row.credits)) == ("success", CREDIT_COST_POST_ASSISTANT)
    assert state.get(format_turn.BILL_KEY) is None and state.get(format_turn.BATCH_KEY) is None
    assert state.get(format_turn.PREFORMATTED_KEY) is None
    [used] = state[SKILLS_USED_LOG_KEY]
    assert [s["slug"] for s in used["skills"]] == [post_format.POST_FORMAT_SLUG]


@pytest.mark.db
async def test_a_text_that_reads_well_is_put_on_the_board_for_free(db, user, model):
    _calls, verdicts, _answers = model
    x = make_x_connection(db, user)
    skill = _default_skill(db, user)
    db.commit()
    verdicts.append({"target": "message_text", "post_refs": [], "new_text": CLEAN})
    state = _state(user, x, [], [skill_entry(skill)], CLEAN)

    await _run("v2", state)

    [staged] = _staged(state)
    assert staged["post"] == CLEAN
    assert [r.status for r in _rows(db, user)] == ["free"]


@pytest.mark.db
@pytest.mark.parametrize("graph", ["v2", "v1"])
async def test_a_text_that_only_lost_its_ask_is_unchanged_and_free(db, user, model, graph):
    """qa FIX (card): "Format this: The museum opens at nine." put that exact sentence on the
    board and charged 3 — the formatted text was held against the whole message, its ask included."""
    _calls, verdicts, _answers = model
    x = make_x_connection(db, user)
    skill = _default_skill(db, user)
    db.commit()
    verdicts.append({"target": "message_text", "post_refs": [], "ask": "Format this:",
                     "new_text": "The museum opens at nine."})
    state = _state(user, x, [], [skill_entry(skill)], "Format this: The museum opens at nine.")

    await _run(graph, state)

    [staged] = _staged(state)
    assert staged["post"] == "The museum opens at nine."
    assert [r.status for r in _rows(db, user)] == ["free"]
    from app.models.assistant_edit_log import AssistantEditLog
    log = db.query(AssistantEditLog).filter(AssistantEditLog.user_id == user.id).one()
    assert log.outcome == "unchanged"


@pytest.mark.db
async def test_a_fixed_text_after_its_ask_is_charged_and_saved_without_the_ask(db, user, model):
    _calls, verdicts, _answers = model
    x = make_x_connection(db, user)
    skill = _default_skill(db, user)
    db.commit()
    verdicts.append({"target": "message_text", "post_refs": [], "ask": "Format this:", "new_text": CLEAN})
    state = _state(user, x, [], [skill_entry(skill)], f"Format this: {MESSY}")

    await _run("v2", state)

    [staged] = _staged(state)
    assert staged["post"] == CLEAN
    assert [r.status for r in _rows(db, user)] == ["success"]


# --- a board post → formatted in place -------------------------------------------------------- #
@pytest.mark.db
@pytest.mark.parametrize("graph", ["v2", "v1"])
async def test_format_post_n_formats_that_board_post(db, user, model, graph):
    calls, verdicts, answers = model
    x = make_x_connection(db, user)
    skill = _default_skill(db, user)
    db.commit()
    answers[MESSY] = CLEAN
    verdicts.append({"target": "board_post", "post_refs": [2], "new_text": None})
    state = _state(user, x, [_card(x, "p1", "Fine."), _card(x, "p2", MESSY)], [skill_entry(skill)],
                   "format post 2")

    events = await _run(graph, state)

    assert _routes(events) == []
    assert calls["format"] == [MESSY]  # post 1 untouched
    assert state["_pending_update:p2"]["content"] == CLEAN and "_pending_update:p1" not in state
    assert _texts(events)[-1] == "Formatted post 2."
    assert _staged(state) == []
    [row] = _rows(db, user)
    assert (row.status, float(row.credits)) == ("success", CREDIT_COST_POST_ASSISTANT)
    assert state["_noop"] is True


async def test_several_board_posts_are_formatted_at_once_in_board_order(monkeypatch):
    """qa: "format posts 1 and 2" formatted one after the other (4.2 s past the verdict). The test DB is one
    connection, so the formats here are faked; each real one opens its own session."""
    from app.agents.graph import format_post
    from app.agents.graph.agent_v2.edit_adapters import run_format

    second_done = asyncio.Event()

    async def fake(state, post, user_id, timing):
        if post["id"] == "p1":  # post 1 finishes last: one after the other, its wait never ends
            await asyncio.wait_for(second_done.wait(), 5)
        else:
            second_done.set()
        timing.update(before=[post["post"]], after=[post["post"].upper()], outcome="changed")
        return "formatted", 0

    monkeypatch.setattr(format_post, "format_board_post", fake)
    state = {"_user_id": "u1", "posts": [{"id": "p1", "post": "a"}, {"id": "p2", "post": "b"}],
             format_turn.BILL_KEY: {"turn": "t", "id": "r1", "changed": 0, "failed": 0, "before": [], "after": []}}

    result = await run_format(state, ["p1", "p2"])

    assert result.text == "Formatted post 1.\n\nFormatted post 2." and result.ok and not result.noop
    assert state[format_turn.BILL_KEY]["changed"] == 2


@pytest.mark.db
async def test_a_board_ref_past_the_board_is_the_agents_turn(db, user, model):
    _calls, verdicts, _answers = model
    x = make_x_connection(db, user)
    skill = _default_skill(db, user)
    db.commit()
    verdicts.append({"target": "board_post", "post_refs": [5], "new_text": None})
    state = _state(user, x, [_card(x, "p1", MESSY)], [skill_entry(skill)], "format post 5")

    events = await _run("v2", state)

    assert _routes(events) == [v2_nodes.AGENT_ROUTE] and _rows(db, user) == []


# --- anything else → the agent, the skill its guidance ---------------------------------------- #
@pytest.mark.db
@pytest.mark.parametrize("graph", ["v2", "v1"])
async def test_write_a_post_about_goes_on_to_the_agent_with_the_skill(db, user, model, graph):
    calls, verdicts, _answers = model
    x = make_x_connection(db, user)
    skill = _default_skill(db, user)
    db.commit()
    verdicts.append({"target": "other", "post_refs": [], "new_text": None})
    state = _state(user, x, [], [skill_entry(skill)], "write a post about remote work")

    events = await _run(graph, state)

    assert _routes(events) == [ON_ROUTE[graph]]
    assert len(calls["verdict"]) == 1 and _staged(state) == []
    assert _rows(db, user) == []  # the fast call is absorbed in the turn's price
    assert state[TURN_SKILLS_KEY][0]["id"] == str(skill.id)  # still the turn's skill
    assert state["_noop"] is False


@pytest.mark.db
async def test_a_failed_verdict_call_leaves_the_turn_to_the_agent(db, user, model):
    _calls, verdicts, _answers = model
    x = make_x_connection(db, user)
    skill = _default_skill(db, user)
    db.commit()
    verdicts.append(RuntimeError("provider down"))
    state = _state(user, x, [], [skill_entry(skill)], MESSY)

    events = await _run("v2", state)

    assert _routes(events) == [v2_nodes.AGENT_ROUTE] and _rows(db, user) == []


# --- who takes the fast path ------------------------------------------------------------------ #
@pytest.mark.db
async def test_an_own_skill_under_the_slug_or_beside_another_skill_takes_no_fast_path(db, user, model):
    calls, _verdicts, _answers = model
    x = make_x_connection(db, user)
    default = _default_skill(db, user)
    [hook] = make_skills(db, user.id, "hook-first")
    default.slug = "my-format"  # the default renamed: a user's own skill now holds the slug
    db.commit()
    [own] = make_skills(db, user.id, "fix-format")

    for skills in ([skill_entry(own)], [skill_entry(default)], [skill_entry(default), skill_entry(hook)]):
        events = await _run("v2", _state(user, x, [], skills, MESSY))
        assert _routes(events) == [v2_nodes.AGENT_ROUTE], skills
    assert calls["verdict"] == []


@pytest.mark.db
@pytest.mark.parametrize("raised", [RuntimeError("boom"), asyncio.CancelledError()])
async def test_a_failure_or_a_stop_releases_the_credit(db, user, model, monkeypatch, raised):
    _calls, verdicts, _answers = model
    x = make_x_connection(db, user)
    skill = _default_skill(db, user)
    db.commit()
    verdicts.append({"target": "message_text", "post_refs": [], "new_text": CLEAN})

    async def broken(ctx, text, formatted=None):
        raise raised
        yield  # an async generator

    monkeypatch.setattr(format_turn, "format_text_post", broken)
    state = _state(user, x, [], [skill_entry(skill)], MESSY)

    if isinstance(raised, asyncio.CancelledError):
        with pytest.raises(asyncio.CancelledError):
            await _run("v2", state)
    else:
        events = await _run("v2", state)
        assert _texts(events) == ["Formatting failed, so this post stays as it was. Try again."]
    assert [r.status for r in _rows(db, user)] == ["failed"]
    assert state.get(format_turn.BILL_KEY) is None and state.get(format_turn.BATCH_KEY) is None
