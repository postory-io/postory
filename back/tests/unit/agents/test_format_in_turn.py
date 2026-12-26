"""Format inside an agent turn — the fast formatter, never a writer.

Agent v2's ``edit`` mode format and ``create`` source format, and the old graph's FORMAT create,
on a real database with only the model faked (``post_format._one_call``; a writer run fails the
test): the texts formatted with their boundaries kept, the new post on the board, and the
billing — a batch of formats alone books one post-assistant reservation and its turn is noop; a
mix bills as a normal turn and books none.
"""

from __future__ import annotations

import pytest

from app.agents.graph import format_turn
from app.agents.graph.agent_v2 import executor
from app.agents.graph.agent_v2.actions import Batch, EditAction
from app.agents.graph.agent_v2.adapters import ActionResult
from app.agents.graph.agent_v2.apply_tool import BATCH_KEY
from app.agents.graph.agent_v2.edit_adapters import run_edit
from app.agents.graph.agent_v2.validate import check_batch
from app.models.assistant_edit_log import AssistantEditLog
from app.models.assistant_request import AssistantRequest
from app.plans import CREDIT_COST_POST_ASSISTANT
from app.services import post_format
from tests.factories import make_credit_purchase, make_user, make_x_connection
from tests.support.fakes.graph import FakeCtx

UPDATED = "2026-11-29T08:00:00+00:00"
MESSY = "i has a typo. and more words here"
CLEAN = "I have a typo.\n\nAnd more words here."


def _no_writer(*_a, **_k):
    raise AssertionError("no writer may run on a format")


@pytest.fixture()
def model(monkeypatch):
    """The formatter's one model call, faked: each text maps to its formatted text (else unchanged)."""
    calls: list = []
    answers: dict = {}

    async def one_call(req, rules, user_id, props=None):
        calls.append(req.post_text)
        if isinstance(answers.get("raise"), BaseException):
            raise answers["raise"]
        if answers.get("during"):
            answers.pop("during")()
        return {"reply": "Fixed.", "new_post_text": answers.get(req.post_text)}

    monkeypatch.setattr(post_format, "_one_call", one_call)
    monkeypatch.setattr("app.agents.graph.pipeline.edits.edit_dispatch_node", _no_writer)
    monkeypatch.setattr("app.agents.graph.pipeline.post_runs.run_writer_attempt", _no_writer)
    return calls, answers


@pytest.fixture()
def user(db):
    funded = make_user(db, plan="free")
    make_credit_purchase(db, funded, credits=int(CREDIT_COST_POST_ASSISTANT * 20))
    db.commit()
    return funded


def _card(conn, pid, text, **extra) -> dict:
    return {"id": pid, "post": text, "parts": None, "social_connection_id": str(conn.id), "accounts_set": True,
            "updated_at": UPDATED, "per_connection_settings": {}, **extra}


def _state(user, conn, posts, **extra) -> dict:
    return {"_user_id": str(user.id), "_session_id": "s-t264", "_timezone": "UTC",
            "social_connection_id": str(conn.id), "social_connection_platform": conn.platform,
            "_connected_accounts": [{"id": str(conn.id), "platform": conn.platform,
                                     "username": conn.platform_username}],
            "posts": posts, "models": {"slug": "sonnet"}, "_turn_message": "format this",
            "_noop": False, **extra}


def _rows(db, user) -> list:
    db.expire_all()
    return db.query(AssistantRequest).filter(AssistantRequest.user_id == user.id).all()


async def _batch(state, actions) -> list[str]:
    state[BATCH_KEY] = {"turn": "i1", "actions": actions, "message": "On it.", "said_beside": True}
    events = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    return [p.text for e in events if e.content for p in e.content.parts or [] if p.text]


# --- the schema and its checks ---------------------------------------------------------------- #
def test_a_format_edit_needs_no_instruction_and_takes_no_media():
    def codes(action):
        batch = Batch.model_validate({"actions": [action]})
        return [e["code"] for e in check_batch({"posts": [{"id": "p1", "post": "x"}]}, batch.actions, [])]

    assert codes({"kind": "edit", "targets": ["1"], "mode": "format"}) == []
    assert "format_no_media" in codes({"kind": "edit", "targets": ["1"], "mode": "format", "photos": [1]})
    assert "needs_instruction" in codes({"kind": "edit", "targets": ["1"], "mode": "polish"})


def test_only_formats_are_formats():
    batch = Batch.model_validate({"actions": [
        {"kind": "edit", "targets": ["1"], "mode": "format"},
        {"kind": "create", "brief": "", "source": "format", "my_text": "x"},
        {"kind": "create", "brief": "", "source": "format", "my_text": "x", "image": {"prompts": ["a cat"]}},
        {"kind": "edit", "targets": ["1"], "mode": "polish", "instruction": "x"},
        {"kind": "create", "brief": "x"},
    ]})
    assert [format_turn.is_format(a) for a in batch.actions] == [True, True, False, False, False]


def test_a_formatted_text_is_split_only_where_a_thread_or_a_hard_cap_needs_it():
    from types import SimpleNamespace

    long = "First sentence here.\n\n" + "word " * 70
    norm = lambda **kw: SimpleNamespace(**{"char_limit": 280, "content_platform": "x", "char_limit_is_default": False,
                                           "is_thread": False, "thread_parts": None, **kw})
    parts, split = format_turn.fitted_parts(norm(), long)
    assert parts and len(parts) >= 2 and split  # over X's hard cap: split where it breaks, every word kept
    assert " ".join(parts).split() == long.split()
    assert format_turn.fitted_parts(norm(), "Short.") == (None, False)
    assert format_turn.fitted_parts(norm(char_limit_is_default=True, char_limit=500), "w " * 300) == (None, False)
    assert format_turn.fitted_parts(norm(content_platform="linkedin"), long) == (None, False)  # no threads there


def test_an_asked_thread_is_split_on_its_own_however_short_the_text():
    """qa FIX: "format the following as a thread with exactly two parts" kept one post."""
    from types import SimpleNamespace

    norm = lambda **kw: SimpleNamespace(**{"char_limit": 280, "content_platform": "x", "char_limit_is_default": False,
                                           "is_thread": True, "thread_parts": None, **kw})
    three = "First idea here.\n\nSecond idea, a bit longer than the first.\n\nThird one."
    parts, split = format_turn.fitted_parts(norm(thread_parts=2), three)
    assert len(parts) == 2 and not split
    assert parts[0].startswith("First idea") and parts[1].endswith("Third one.")
    assert " ".join(parts).split() == three.split()  # every word, in order
    assert format_turn.fitted_parts(norm(), three)[0] == ["First idea here.",
                                                          "Second idea, a bit longer than the first.", "Third one."]
    # One paragraph, two parts asked: at its sentences.
    assert format_turn.fitted_parts(norm(thread_parts=2), "One sentence. Another one.")[0] == \
        ["One sentence.", "Another one."]
    # Nothing asked, under the limit: one post.
    assert format_turn.fitted_parts(norm(is_thread=False), three) == (None, False)
    # An asked part over the per-part cap is split there too, no word lost.
    long = "Short start.\n\n" + "word " * 70
    parts, split = format_turn.fitted_parts(norm(thread_parts=2), long)
    assert len(parts) >= 3 and split and " ".join(parts).split() == long.split()


# --- edit mode format ------------------------------------------------------------------------- #
@pytest.mark.db
async def test_an_edit_format_formats_every_part_with_no_writer_and_keeps_the_boundaries(db, user, model):
    calls, answers = model
    x = make_x_connection(db, user)
    db.commit()
    answers.update({"part one": "Part one.", "part three": "Part three."})
    thread = _card(x, "p2", "part one", parts=["part one", "Part two.", "part three"], is_thread=True)
    state = _state(user, x, [_card(x, "p1", "Fine."), thread])

    [result] = [r async for r in run_edit(FakeCtx(state), EditAction(kind="edit", targets=["2"], mode="format"), {})]

    assert isinstance(result, ActionResult) and result.ok and not result.noop
    assert result.text == "Formatted post 2."
    staged = state["_pending_update:p2"]
    assert staged["parts"] == ["Part one.", "Part two.", "Part three."]
    assert calls == ["part one", "Part two.", "part three"]  # post 1 untouched, each part on its own
    assert "_pending_update:p1" not in state
    assert _rows(db, user) == []  # no bill open: the turn's batch decides


# --- a formatted post that won't go out ------------------------------------------------- #
@pytest.fixture()
def blocked(monkeypatch):
    """``card_issues``, faked: the posts in the set lack media; each read kept, with the text it saw."""
    from app.agents.graph.pipeline import blocker_line

    held, reads = {"p1", "p2"}, []

    def read(user_id, state, posts):
        reads.append([(p["id"], p["post"]) for p in posts])
        cid = state["social_connection_id"]
        return [[{"account_id": cid, "code": "media_required", "kind": "media", "field": "", "message": "m"}]
                if p["id"] in held else [] for p in posts]

    monkeypatch.setattr(blocker_line, "read_blockers", read)
    return held, reads


def _line(conn, posts: str) -> str:
    return (f"Heads-up: {posts} can't go out yet on X @{conn.platform_username} (needs media) — say \"fix them\" "
            "and I'll fix what I can.")


@pytest.mark.db
async def test_a_format_ends_on_the_line_of_a_post_that_wont_go_out(db, user, model, blocked):
    _calls, answers = model
    _held, reads = blocked
    x = make_x_connection(db, user)
    db.commit()
    answers[MESSY] = CLEAN
    state = _state(user, x, [_card(x, "p1", MESSY), _card(x, "p2", "Fine.")])

    lines = await _batch(state, [{"kind": "edit", "targets": ["1"], "mode": "format"}])

    # Read of the formatted post as the merge leaves it, alone.
    assert lines[-1] == f"Formatted post 1.\n\n{_line(x, 'post 1')}"
    assert reads == [[("p1", CLEAN)]]
    assert [r.status for r in _rows(db, user)] == ["success"] and state["_noop"] is True


@pytest.mark.db
@pytest.mark.parametrize("text, holds, reply", [("Fine.", True, "Post 1 already reads well."),
                                                (MESSY, False, "Formatted post 1.")])
async def test_a_format_that_changed_nothing_or_whose_post_can_go_out_says_no_line(db, user, model, blocked, text,
                                                                                   holds, reply):
    _calls, answers = model
    x = make_x_connection(db, user)
    db.commit()
    answers[MESSY] = CLEAN
    if not holds:
        blocked[0].clear()
    state = _state(user, x, [_card(x, "p1", text)])

    assert (await _batch(state, [{"kind": "edit", "targets": ["1"], "mode": "format"}]))[-1] == reply


@pytest.mark.db
async def test_several_formats_of_one_batch_say_the_line_once_at_its_end(db, user, model, blocked):
    _calls, answers = model
    x = make_x_connection(db, user)
    db.commit()
    answers.update({MESSY: CLEAN, "teh second": "The second."})
    state = _state(user, x, [_card(x, "p1", MESSY), _card(x, "p2", "teh second")])

    lines = await _batch(state, [{"kind": "edit", "targets": ["1"], "mode": "format"},
                                 {"kind": "edit", "targets": ["2"], "mode": "format"}])

    assert lines[-1] == f"Formatted post 1.\n\nFormatted post 2.\n\n{_line(x, 'posts 1 and 2')}"
    assert blocked[1] == [[("p1", CLEAN), ("p2", "The second.")]]


@pytest.mark.db
async def test_the_line_is_said_in_the_turns_language_once(db, user, model, blocked, monkeypatch):
    from app.agents.graph import reply_language

    _calls, answers = model
    x = make_x_connection(db, user)
    db.commit()
    answers[MESSY] = CLEAN
    said = []

    async def translate(language, text, usable):
        said.append(text)
        return text.replace("Formatted post 1.", "Пост 1 відформатовано.")

    async def nothing(*_a):
        return None

    monkeypatch.setattr(reply_language, "_translate", translate)
    monkeypatch.setattr(reply_language, "_cached", nothing)
    monkeypatch.setattr(reply_language, "_remember", nothing)
    state = _state(user, x, [_card(x, "p1", MESSY)], _reply_language="Ukrainian")

    reply = (await _batch(state, [{"kind": "edit", "targets": ["1"], "mode": "format"}]))[-1]

    assert reply.startswith("Пост 1 відформатовано.") and "say «виправ їх» and" in reply and len(said) == 1
    # The old graph's: raw here, said by create_finalize.
    state = _state(user, x, [_card(x, "p1", MESSY)], _reply_language="Ukrainian")
    text, ran = await format_turn.format_named_posts(state, ["p1"], "i1")
    assert ran and reply_language.FIX_THEM_SLOT in text and len(said) == 1


@pytest.mark.parametrize("language, calls", [("Ukrainian", 1), ("English", 0), ("", 0)])
async def test_a_format_of_two_posts_is_a_paragraph_each_in_the_turns_language(blocked, monkeypatch, language, calls):
    """No Heads-up line, and the reply still goes out in the chat's language, by one call. The formats are
    faked (the test DB is one connection)."""
    from app.agents.graph import format_post, reply_language
    from app.agents.graph.agent_v2.edit_adapters import run_format
    from app.services import llm

    said = []

    async def formatted(state, post, user_id, timing):
        return ("formatted" if post["id"] == "p1" else "unchanged"), 0

    async def complete_result(prompt, **_k):
        said.append(prompt)
        return type("R", (), {"text": "<translation>Пост 1 відформатовано.\n\nПост 2 уже добре читається."
                                      "</translation>"})()

    async def nothing(*_a):
        return None

    monkeypatch.setattr(format_post, "format_board_post", formatted)
    monkeypatch.setattr(llm, "get_llm_client", lambda: type("C", (), {"complete_result": staticmethod(complete_result)}))
    monkeypatch.setattr(reply_language, "_cached", nothing)
    monkeypatch.setattr(reply_language, "_remember", nothing)
    english = "Formatted post 1.\n\nPost 2 already reads well."
    state = {"_user_id": "u1", "posts": [{"id": "p1", "post": "a"}, {"id": "p2", "post": "b"}],
             "_reply_language": language}

    result = await run_format(state, ["p1", "p2"])

    assert result.text == ("Пост 1 відформатовано.\n\nПост 2 уже добре читається." if calls else english)
    assert len(said) == calls
    # The old graph's lines are create_finalize's to say: the same paragraphs, raw.
    assert (await run_format(state, ["p1", "p2"], localized=False)).text == english and len(said) == calls


# --- the batch's billing ---------------------------------------------------------------------- #
@pytest.mark.db
async def test_a_batch_of_formats_alone_costs_the_assistant_price_once(db, user, model):
    _calls, answers = model
    x = make_x_connection(db, user)
    db.commit()
    answers.update({MESSY: CLEAN, "teh second": "The second."})
    state = _state(user, x, [_card(x, "p1", MESSY), _card(x, "p2", "teh second")])

    lines = await _batch(state, [{"kind": "edit", "targets": ["1"], "mode": "format"},
                                 {"kind": "edit", "targets": ["2"], "mode": "format"}])

    assert lines[-1] == "Formatted post 1.\n\nFormatted post 2."
    assert state["_noop"] is True  # the chat turn bills nothing
    assert state["posts"][0]["post"] == CLEAN and state["posts"][1]["post"] == "The second."
    [row] = _rows(db, user)
    assert (row.status, float(row.credits)) == ("success", CREDIT_COST_POST_ASSISTANT)
    log = db.query(AssistantEditLog).filter(AssistantEditLog.request_id == row.id).one()
    assert (log.caller, log.outcome) == ("chat_format", "changed")
    assert state.get(format_turn.BILL_KEY) is None and state.get(format_turn.BATCH_KEY) is None


@pytest.mark.db
async def test_a_format_that_changes_nothing_is_free(db, user, model):
    x = make_x_connection(db, user)
    db.commit()
    state = _state(user, x, [_card(x, "p1", "Already fine.")])

    lines = await _batch(state, [{"kind": "edit", "targets": ["1"], "mode": "format"}])

    assert lines[-1] == "Post 1 already reads well."
    assert state["_noop"] is True
    assert [r.status for r in _rows(db, user)] == ["free"]


@pytest.mark.db
async def test_a_format_model_error_releases_the_credit(db, user, model):
    _calls, answers = model
    x = make_x_connection(db, user)
    db.commit()
    answers["raise"] = RuntimeError("provider down")
    state = _state(user, x, [_card(x, "p1", MESSY)])

    lines = await _batch(state, [{"kind": "edit", "targets": ["1"], "mode": "format"}])

    assert lines[-1] == "Formatting failed, so post 1 stays as it was. Try again."
    assert "_pending_update:p1" not in state and state["posts"][0]["post"] == MESSY
    assert [r.status for r in _rows(db, user)] == ["failed"]


@pytest.mark.db
async def test_a_format_mixed_with_another_action_bills_as_a_turn_and_books_no_assistant_row(db, user, model,
                                                                                             monkeypatch):
    _calls, answers = model
    x = make_x_connection(db, user)
    db.commit()
    answers[MESSY] = CLEAN

    async def create(ctx, action, made=None):
        ctx.state["_pending_post:n1"] = {"id": "n1", "post": "New one", "created_at": "1"}
        yield ActionResult(ok=True, noop=False, text="Wrote it.", post_ids=["n1"])

    monkeypatch.setitem(executor.ADAPTERS, "create", create)
    state = _state(user, x, [_card(x, "p1", MESSY)])

    await _batch(state, [{"kind": "edit", "targets": ["1"], "mode": "format"}, {"kind": "create", "brief": "x"}])

    assert state["_noop"] is False
    assert state["posts"][0]["post"] == CLEAN  # formatted all the same, by the formatter
    assert _rows(db, user) == []


# --- create source format --------------------------------------------------------------------- #
@pytest.mark.db
async def test_a_create_format_puts_the_formatted_text_on_the_board_as_a_new_post(db, user, model):
    calls, answers = model
    x = make_x_connection(db, user)
    db.commit()
    answers[MESSY] = CLEAN
    state = _state(user, x, [_card(x, "p1", "Old post.")], _turn_message=f"format this: {MESSY}")

    lines = await _batch(state, [{"kind": "create", "brief": "", "source": "format", "my_text": MESSY}])

    assert calls == [MESSY]
    new = [p for p in state["posts"] if p["id"] != "p1"]
    assert len(new) == 1 and new[0]["post"] == CLEAN and not new[0].get("parts")
    assert "post 2" in lines[-1].lower()
    assert state["_noop"] is True
    [row] = _rows(db, user)
    assert row.status == "success"


@pytest.mark.db
async def test_the_skill_fast_path_function_creates_one_formatted_post(db, user, model):
    _calls, answers = model
    x = make_x_connection(db, user)
    db.commit()
    answers[MESSY] = CLEAN
    state = _state(user, x, [], _turn_message=MESSY)
    ctx = FakeCtx(state, invocation_id="i1")

    assert await format_turn.open_bill(state, "i1") is None
    results = [r async for r in format_turn.format_text_post(ctx, MESSY) if isinstance(r, ActionResult)]
    await format_turn.close_bill(state)

    assert results[-1].ok and len(results[-1].post_ids) == 1
    staged = state[f"_pending_post:{results[-1].post_ids[0]}"]
    assert staged["post"] == CLEAN
    assert [r.status for r in _rows(db, user)] == ["success"] and state["_noop"] is True


# --- the old graph's FORMAT create ------------------------------------------------------------ #
@pytest.mark.db
async def test_the_old_graphs_format_create_runs_the_formatter_and_bills_the_assistant_price(db, user, model):
    from app.agents.graph.pipeline.dispatch import create_dispatch_node

    calls, answers = model
    x = make_x_connection(db, user)
    db.commit()
    answers[MESSY] = CLEAN
    state = _state(user, x, [], _turn_message=MESSY)
    ctx = FakeCtx(state, invocation_id="old-1", run_node=_no_writer)

    events = [e async for e in create_dispatch_node(ctx, {"brief": "format", "sub_mode": "FORMAT",
                                                           "source_text": MESSY, "count": 1})]

    summary = next(e.output for e in reversed(events) if getattr(e, "output", None))
    assert summary["created"] == 1 and calls == [MESSY]
    [staged] = [v for k, v in state.items() if k.startswith("_pending_post:") and v]
    assert staged["post"] == CLEAN
    assert state["_noop"] is True
    [row] = _rows(db, user)
    assert (row.status, float(row.credits)) == ("success", CREDIT_COST_POST_ASSISTANT)


# --- review F01: a format never replaces a saved card unguarded ------------------------------- #
def test_a_create_format_that_replaces_a_post_is_refused_with_the_edit_to_use():
    batch = Batch.model_validate({"actions": [
        {"kind": "create", "brief": "", "source": "format", "my_text": "x", "replaces": ["1"]}]})
    errors = check_batch({"posts": [{"id": "p1", "post": "x"}], "_turn_message": "x"}, batch.actions, [])
    assert [(e["field"], e["code"]) for e in errors] == [("replaces", "format_no_replaces")]


async def _old_graph_format_of_post_1(state):
    from app.agents.graph.pipeline.dispatch import create_dispatch_node
    from app.agents.graph.pipeline.regeneration import REGENERATE_IDS_KEY

    state[REGENERATE_IDS_KEY] = ["p1"]
    ctx = FakeCtx(state, invocation_id="old-2", run_node=_no_writer)
    events = [e async for e in create_dispatch_node(ctx, {"brief": "format post 1", "sub_mode": "FORMAT",
                                                           "source_text": MESSY, "count": 1})]
    return next(e.output for e in reversed(events) if getattr(e, "output", None))


@pytest.mark.db
async def test_the_old_graphs_format_of_a_saved_card_formats_it_in_place_against_its_version(db, user, model):
    from app.models.post import Post
    from tests.factories import make_post

    _calls, answers = model
    x = make_x_connection(db, user)
    draft = make_post(db, user, content=MESSY, social_connection_id=x.id)
    db.commit()
    answers[MESSY] = CLEAN
    state = _state(user, x, [_card(x, "p1", MESSY, saved_draft_id=str(draft.id), saved_revision=UPDATED)])

    summary = await _old_graph_format_of_post_1(state)

    assert summary == {"created": 0, "failed": 0, "formatted_reply": "Formatted post 1."}
    assert state["_pending_update:p1"]["content"] == CLEAN
    assert not [k for k, v in state.items() if k.startswith("_pending_post:") and v]  # no replacement post
    db.expire_all()
    assert db.get(Post, draft.id).content == CLEAN
    assert [r.status for r in _rows(db, user)] == ["success"] and state["_noop"] is True


@pytest.mark.db
async def test_a_calendar_save_during_that_format_wins_and_costs_nothing(db, user, model):
    from app.models.post import Post
    from tests.factories import make_post

    _calls, answers = model
    x = make_x_connection(db, user)
    draft = make_post(db, user, content=MESSY, social_connection_id=x.id)
    db.commit()
    answers[MESSY] = CLEAN

    def calendar_save():
        db.query(Post).filter(Post.id == draft.id).update({"content": "My Calendar edit."})
        db.commit()

    answers["during"] = calendar_save
    state = _state(user, x, [_card(x, "p1", MESSY, saved_draft_id=str(draft.id), saved_revision=UPDATED)])

    summary = await _old_graph_format_of_post_1(state)

    assert summary["formatted_reply"] == "Post 1 changed elsewhere, formatting not applied."
    assert "_pending_update:p1" not in state
    assert not [k for k, v in state.items() if k.startswith("_pending_post:") and v]
    db.expire_all()
    assert db.get(Post, draft.id).content == "My Calendar edit."
    assert [r.status for r in _rows(db, user)] != ["success"]  # nothing charged


# --- review F05: a Stop while the reservation is booked holds no credit ----------------------- #
@pytest.mark.db
async def test_a_stop_while_the_bill_waits_on_the_credit_lock_releases_what_it_booked(db, user, monkeypatch):
    import asyncio
    import threading

    from app.services import assistant_credit

    real = assistant_credit.reserve
    waiting, gate, booked = threading.Event(), threading.Event(), threading.Event()

    def slow_reserve(session, who, **kw):
        waiting.set()
        gate.wait(10)  # the credit lock held by another request
        try:
            return real(session, who, **kw)
        finally:
            booked.set()

    monkeypatch.setattr(assistant_credit, "reserve", slow_reserve)
    state = {"_user_id": str(user.id)}
    task = asyncio.ensure_future(format_turn.open_bill(state, "t-stop"))
    assert await asyncio.to_thread(waiting.wait, 10)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    gate.set()
    await asyncio.to_thread(booked.wait, 10)
    for _ in range(250):  # the reserve thread releases it right after booking
        if [r.status for r in _rows(db, user)] == ["failed"]:
            break
        await asyncio.sleep(0.02)
    assert [r.status for r in _rows(db, user)] == ["failed"]
    assert state.get(format_turn.BILL_KEY) is None


# --- the skill a format runs by, on the reply ----------------------------------- #
def _formatter(db, user, **fields):
    from app.services.skills import list_user_skills

    row = next(s for s in list_user_skills(db, user.id) if s.slug == post_format.POST_FORMAT_SLUG)
    for name, value in fields.items():
        setattr(row, name, value)
    db.commit()
    return row


def _used(state) -> list:
    from app.agents.shared.turn_skills import SKILLS_USED_LOG_KEY

    return [(e["turn_id"], [(s["slug"], s["auto"]) for s in e["skills"]]) for e in state.get(SKILLS_USED_LOG_KEY) or []]


FORMATS = [{"kind": "create", "brief": "", "source": "format", "my_text": MESSY},
           # Two actions, one after the other: an action's posts are formatted at once, in threads that
           # would share the tests' one connection.
           {"kind": "edit", "targets": ["1"], "mode": "format"},
           {"kind": "edit", "targets": ["2"], "mode": "format"}]


@pytest.fixture()
def no_stamp(monkeypatch):
    """``last_used_at`` is stamped from a thread nothing awaits: the tests' one connection has no second user."""
    monkeypatch.setattr("app.agents.shared.turn_skills._stamp_used", lambda ids: None)


@pytest.mark.db
@pytest.mark.parametrize("actions", [FORMATS[:1], FORMATS[1:], FORMATS], ids=["create", "edit", "both"])
async def test_a_format_by_the_users_default_row_names_it_once_and_gives_it_to_no_writer(
        db, user, model, no_stamp, actions):
    from app.agents.shared.turn_skills import ACTIVE_SKILLS_KEY

    _calls, answers = model
    x = make_x_connection(db, user)
    _formatter(db, user)
    answers.update({MESSY: CLEAN, "one": "One.", "two": "Two."})
    state = _state(user, x, [_card(x, "p1", "one"), _card(x, "p2", "two")], _turn={"task_id": "i1"})

    await _batch(state, actions)

    assert _used(state) == [("i1", [(post_format.POST_FORMAT_SLUG, True)])]
    assert not state.get(ACTIVE_SKILLS_KEY)


@pytest.mark.db
@pytest.mark.parametrize("fields", [{"enabled": False}, {"is_default": False}, {"instructions": "  "}],
                         ids=["off", "own-skill", "blank"])
async def test_a_format_by_the_built_in_rules_names_no_skill(db, user, model, no_stamp, fields):
    x = make_x_connection(db, user)
    _formatter(db, user, **fields)
    state = _state(user, x, [_card(x, "p1", "one"), _card(x, "p2", "two")], _turn={"task_id": "i1"})

    await _batch(state, FORMATS)

    assert sorted(model[0]) == sorted([MESSY, "one", "two"]) and _used(state) == []


@pytest.mark.db
async def test_a_format_that_never_ran_names_no_skill_and_a_chip_stays_the_users(db, user, model, no_stamp):
    from app.agents.shared.turn_skills import ACTIVE_SKILLS_KEY, skill_entry

    x = make_x_connection(db, user)
    row = _formatter(db, user)
    state = _state(user, x, [_card(x, "p1", "  ")], _turn={"task_id": "i1"})
    await _batch(state, [{"kind": "edit", "targets": ["1"], "mode": "format"}])  # no words to format
    assert model[0] == [] and _used(state) == []

    state = _state(user, x, [_card(x, "p1", "one"), _card(x, "p2", "two")], _turn={"task_id": "i1"},
                   **{ACTIVE_SKILLS_KEY: [skill_entry(row)]})
    await _batch(state, FORMATS)
    assert _used(state) == [("i1", [("fix-format", False)])]
