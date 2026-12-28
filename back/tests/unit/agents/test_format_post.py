"""The chat post card's Format — the ``format_post`` turn.

The click's request (one post), its route past the router in both graphs, and the node
on a real database with only the model faked (``post_format._one_call``): the board
staged for the merge (History, undo), a thread's parts and each version formatted in
place, a text over its cap kept, nothing changed free, a save made meanwhile never
overwritten, and the one charge — the assistant's reservation at its price, the turn's
own request ``noop``.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.agents.graph import format_post as fp
from app.agents.shared.constants import FORMAT_POST_INTENT, TURN_INTENT_KEY, TURN_POST_IDS_KEY, TURN_RECORD_KEY
from app.models.assistant_edit_log import AssistantEditLog
from app.models.assistant_request import AssistantRequest
from app.models.post import Post
from app.plans import CREDIT_COST_POST_ASSISTANT
from app.schemas.session import SendMessageRequest
from app.services import post_format
from tests.factories import make_credit_purchase, make_post, make_user, make_x_connection
from tests.factories.connections import make_threads_connection
from tests.support.fakes.graph import FakeCtx

#: The chat's graph runs on a catalogue row.
pytestmark = pytest.mark.usefixtures("model_rows")

UPDATED = "2026-11-29T08:00:00+00:00"


# --- the request ------------------------------------------------------------------------------ #
def test_a_format_click_names_exactly_one_post():
    req = SendMessageRequest(message="Fix & format", intent="format_post", post_ids=["p1"])
    assert req.intent == FORMAT_POST_INTENT and req.post_ids == ["p1"]
    for ids in (None, [], ["p1", "p2"]):
        with pytest.raises(ValidationError):
            SendMessageRequest(message="Fix & format", intent="format_post", post_ids=ids)


# --- the route -------------------------------------------------------------------------------- #
@pytest.fixture
def no_board_read(monkeypatch):
    monkeypatch.setattr("app.services.sessions.board_view.turn_board", lambda state: {"gone": [], "drafts": {}})


async def test_both_graphs_send_a_format_click_to_the_format_node(no_board_read):
    from app.agents.graph.agent_v2 import nodes as v2_nodes
    from app.agents.graph.posts_workflow import posts_entry_node

    for entry in (posts_entry_node, v2_nodes.agent_entry_node):
        ctx = FakeCtx({TURN_INTENT_KEY: FORMAT_POST_INTENT, TURN_POST_IDS_KEY: ["p1"], "posts": []})
        events = [e async for e in entry(ctx, None)]
        assert [e.actions.route for e in events] == [fp.FORMAT_ROUTE], entry


def test_the_format_node_is_wired_terminal_in_both_graphs():
    from app.agents.graph.agent_v2.workflow import build_agent_workflow
    from app.agents.graph.posts_workflow import build_posts_workflow

    for wf, entry in ((build_posts_workflow(), "posts_entry"), (build_agent_workflow(), "agent_entry")):
        routed = next(e[1] for e in wf.edges if getattr(e[0], "name", None) == entry and isinstance(e[1], dict))
        assert routed[fp.FORMAT_ROUTE].name == "format_post"
        assert not [e for e in wf.edges if getattr(e[0], "name", None) == "format_post"]  # its own reply ends it


# --- texts ------------------------------------------------------------------------------------ #
def test_every_text_has_its_slot_and_a_thread_keeps_its_boundaries():
    post = {"id": "p1", "post": "one", "parts": ["one", "two", "three"],
            "per_connection_settings": {"th": {"parts_override": ["a", "b"]}, "bs": {"content_override": "c"},
                                        "gone": {"content_override": "not its account"}}}
    slots = fp.collect_texts({}, post, [("x1", "x", {}), ("th", "threads", {}), ("bs", "bluesky", {})])
    assert [s.where for s in slots] == [("main", 0), ("main", 1), ("main", 2), ("parts", "th", 0),
                                        ("parts", "th", 1), ("content", "bs")]
    assert [(s.platform, s.limit) for s in slots[3:]] == [("threads", 500), ("threads", 500), ("bluesky", 300)]
    update = fp.formatted_update(post, slots, ["One.", None, "Three.", None, "B.", "C."])
    assert update["content"] == "One." and update["parts"] == ["One.", "two", "Three."]
    assert update["per_connection_settings"]["th"]["parts_override"] == ["a", "B."]
    assert update["per_connection_settings"]["bs"]["content_override"] == "C."
    assert update["per_connection_settings"]["gone"] == {"content_override": "not its account"}
    assert post["per_connection_settings"]["th"]["parts_override"] == ["a", "b"]  # the board post is untouched
    assert fp.formatted_update(post, slots, [None] * len(slots)) is None


# --- the node, on the database ---------------------------------------------------------------- #
@pytest.fixture()
def user(db):
    funded = make_user(db, plan="free")
    make_credit_purchase(db, funded, credits=int(CREDIT_COST_POST_ASSISTANT * 20))
    db.commit()
    return funded


@pytest.fixture()
def model(monkeypatch):
    """The formatter's one model call, faked: each text maps to its formatted text (else unchanged)."""
    calls: list = []
    answers: dict = {}

    async def one_call(req, rules, user_id, props=None):
        calls.append((req.post_text, req.quick_action, rules))
        if isinstance(answers.get("raise"), BaseException):
            raise answers["raise"]
        hook = answers.get("during")
        if hook:
            hook()
        return {"reply": "Fixed.", "new_post_text": answers.get(req.post_text)}

    monkeypatch.setattr(post_format, "_one_call", one_call)
    return calls, answers


def _state(user, conn, card, **extra) -> dict:
    return {"_user_id": str(user.id), "_session_id": "s-format", "_timezone": "UTC",
            "social_connection_id": str(conn.id), "social_connection_platform": conn.platform,
            "_connected_accounts": [{"id": str(conn.id), "platform": conn.platform,
                                     "username": conn.platform_username}],
            "posts": [card], TURN_INTENT_KEY: FORMAT_POST_INTENT, TURN_POST_IDS_KEY: [card["id"]],
            TURN_RECORD_KEY: {"message": "Fix & format", "started_at": datetime.now(timezone.utc).timestamp()},
            **extra}


def _card(conn, text="i has a typo. and more", draft=None, **extra) -> dict:
    card = {"id": "p1", "post": text, "parts": None, "social_connection_id": str(conn.id),
            "accounts_set": True, "updated_at": UPDATED, "per_connection_settings": {}, **extra}
    if draft is not None:
        card.update(saved_draft_id=str(draft.id), saved_revision=UPDATED)
    return card


async def _click(state) -> str:
    events = [e async for e in fp.format_post_node(FakeCtx(state), None)]
    assert len(events) == 1
    return events[0].content.parts[0].text


def _rows(db, user) -> list:
    db.expire_all()
    return db.query(AssistantRequest).filter(AssistantRequest.user_id == user.id).all()


pytestmark_db = pytest.mark.db


@pytestmark_db
async def test_the_clicks_reply_is_in_the_chats_language(db, user, model, monkeypatch):
    """"Formatted post 1." in a Ukrainian chat."""
    from unittest.mock import AsyncMock

    from app.agents.graph import reply_language

    monkeypatch.setattr(reply_language, "_translate", AsyncMock(return_value="Відформатовано пост 1."))
    monkeypatch.setattr(reply_language, "_cached", AsyncMock(return_value=None))
    monkeypatch.setattr(reply_language, "_remember", AsyncMock())
    x = make_x_connection(db, user)
    db.commit()
    model[1]["i has a typo. and more"] = "I have a typo."
    state = _state(user, x, _card(x), **{reply_language.REPLY_LANGUAGE_KEY: "Ukrainian"})
    assert await _click(state) == "Відформатовано пост 1."


@pytestmark_db
async def test_a_chat_post_is_formatted_on_the_board_and_billed_once_at_the_assistant_price(db, user, model):
    calls, answers = model
    x = make_x_connection(db, user)
    db.commit()
    answers["i has a typo. and more"] = "I have a typo.\n\nAnd more."
    state = _state(user, x, _card(x))

    assert await _click(state) == "Formatted post 1."

    staged = state["_pending_update:p1"]
    assert staged["content"] == "I have a typo.\n\nAnd more." and state["_has_pending_update"]
    assert "saved_revision" not in staged  # never saved: the board alone
    assert state["posts"][0]["post"] == "i has a typo. and more"  # the merge applies it (History, undo)
    assert state["_noop"] is True  # the turn's own request bills nothing
    assert [(text, action) for text, action, _rules in calls] == [("i has a typo. and more", "fix-format")]
    assert calls[0][2] == post_format.POST_FORMAT_INSTRUCTIONS
    [row] = _rows(db, user)
    assert (row.status, float(row.credits)) == ("success", CREDIT_COST_POST_ASSISTANT)
    log = db.query(AssistantEditLog).filter(AssistantEditLog.request_id == row.id).one()
    assert (log.caller, log.outcome) == ("chat_format", "changed")
    assert db.query(Post).filter(Post.user_id == user.id).count() == 0  # no draft made


@pytestmark_db
async def test_a_thread_and_its_versions_are_formatted_part_by_part(db, user, model, monkeypatch):
    _calls, answers = model
    x = make_x_connection(db, user)
    th = make_threads_connection(db, user, platform_username="me_th")
    db.commit()
    answers.update({"part one": "Part one.", "part three": "Part three.", "th two": "Th two."})
    card = _card(x, "part one", parts=["part one", "Part two.", "part three"], is_thread=True,
                 per_connection_settings={str(th.id): {"target": True, "parts_override": ["Th one.", "th two"]}})
    monkeypatch.setattr(fp, "_accounts", lambda snapshot, post: [(str(x.id), "x", {}), (str(th.id), "threads", {})])
    state = _state(user, x, card)

    assert await _click(state) == "Formatted post 1."

    staged = state["_pending_update:p1"]
    assert staged["parts"] == ["Part one.", "Part two.", "Part three."] and staged["content"] == "Part one."
    assert staged["per_connection_settings"][str(th.id)] == {"target": True, "parts_override": ["Th one.", "Th two."]}
    assert [r.status for r in _rows(db, user)] == ["success"]


@pytestmark_db
async def test_a_text_past_its_cap_keeps_its_original_and_the_reply_says_so(db, user, model, monkeypatch):
    _calls, answers = model
    x = make_x_connection(db, user)
    db.commit()
    answers["short one"] = "Short one."
    answers["the threads one"] = "T" * 501
    card = _card(x, "short one", per_connection_settings={"th1": {"target": True, "content_override": "the threads one"}})
    monkeypatch.setattr(fp, "_accounts", lambda snapshot, post: [(str(x.id), "x", {}), ("th1", "threads", {})])
    state = _state(user, x, card)

    assert await _click(state) == ("Formatted post 1. One of its texts stays as it was: formatted, it would pass "
                                   "its network's limit.")
    staged = state["_pending_update:p1"]
    assert staged["content"] == "Short one." and "per_connection_settings" not in staged


@pytestmark_db
async def test_a_post_that_already_reads_well_costs_nothing(db, user, model):
    x = make_x_connection(db, user)
    db.commit()
    state = _state(user, x, _card(x, "Already fine."))

    assert await _click(state) == "Post 1 already reads well."
    assert "_pending_update:p1" not in state
    assert [r.status for r in _rows(db, user)] == ["free"]


@pytestmark_db
async def test_a_post_with_no_text_is_answered_free_with_no_model_call(db, user, model):
    calls, _answers = model
    x = make_x_connection(db, user)
    db.commit()
    state = _state(user, x, _card(x, "  "))

    assert await _click(state) == "Post 1 has no text to format."
    assert calls == [] and _rows(db, user) == []


@pytestmark_db
async def test_a_model_error_releases_the_credit_and_changes_nothing(db, user, model):
    _calls, answers = model
    x = make_x_connection(db, user)
    db.commit()
    answers["raise"] = RuntimeError("provider down")
    state = _state(user, x, _card(x))

    assert await _click(state) == "Formatting failed, so post 1 stays as it was. Try again."
    assert "_pending_update:p1" not in state
    assert [r.status for r in _rows(db, user)] == ["failed"]


@pytestmark_db
async def test_a_stop_during_the_format_releases_the_credit_and_changes_nothing(db, user, model):
    import asyncio

    _calls, answers = model
    x = make_x_connection(db, user)
    db.commit()
    answers["raise"] = asyncio.CancelledError()
    state = _state(user, x, _card(x))

    with pytest.raises(asyncio.CancelledError):
        await _click(state)
    assert "_pending_update:p1" not in state
    [row] = _rows(db, user)
    assert row.status == "failed"
    assert db.query(AssistantEditLog).filter(AssistantEditLog.request_id == row.id).one().outcome == "stopped"


@pytestmark_db
async def test_a_saved_card_writes_its_draft_against_the_version_it_read(db, user, model):
    _calls, answers = model
    x = make_x_connection(db, user)
    draft = make_post(db, user, content="i has a typo. and more", social_connection_id=x.id)
    db.commit()
    answers["i has a typo. and more"] = "I have a typo. And more."
    state = _state(user, x, _card(x, draft=draft))

    assert await _click(state) == "Formatted post 1."

    staged = state["_pending_update:p1"]
    assert staged["saved_revision"] == staged["updated_at"]  # the draft holds the board's revision
    db.expire_all()
    assert db.get(Post, draft.id).content == "I have a typo. And more."
    assert [r.status for r in _rows(db, user)] == ["success"]


@pytestmark_db
async def test_a_save_made_during_the_format_wins_and_nothing_is_charged(db, user, model):
    _calls, answers = model
    x = make_x_connection(db, user)
    draft = make_post(db, user, content="i has a typo. and more", social_connection_id=x.id)
    db.commit()
    answers["i has a typo. and more"] = "I have a typo. And more."

    def calendar_save():
        db.query(Post).filter(Post.id == draft.id).update({"content": "My Calendar edit."})
        db.commit()

    answers["during"] = calendar_save
    state = _state(user, x, _card(x, draft=draft))

    assert await _click(state) == "Post 1 changed elsewhere, formatting not applied."

    assert "_pending_update:p1" not in state
    db.expire_all()
    assert db.get(Post, draft.id).content == "My Calendar edit."
    [row] = _rows(db, user)
    assert row.status == "failed"
    log = db.query(AssistantEditLog).filter(AssistantEditLog.request_id == row.id).one()
    assert log.outcome == "conflict"


@pytestmark_db
@pytest.mark.parametrize("gone", ["deleted", "archived"])
async def test_a_draft_gone_during_the_format_is_a_conflict_and_nothing_is_charged(db, user, model, gone):
    """The card write skips its version check on a missing draft: the format refuses it first."""
    _calls, answers = model
    x = make_x_connection(db, user)
    draft = make_post(db, user, content="i has a typo. and more", social_connection_id=x.id)
    db.commit()
    answers["i has a typo. and more"] = "I have a typo. And more."

    def gone_elsewhere():
        query = db.query(Post).filter(Post.id == draft.id)
        query.delete() if gone == "deleted" else query.update({"status": "archived"})
        db.commit()

    answers["during"] = gone_elsewhere
    state = _state(user, x, _card(x, draft=draft))

    assert await _click(state) == "Post 1 changed elsewhere, formatting not applied."

    assert "_pending_update:p1" not in state
    assert state["posts"][0]["post"] == "i has a typo. and more"
    [row] = _rows(db, user)
    assert row.status == "failed"
    log = db.query(AssistantEditLog).filter(AssistantEditLog.request_id == row.id).one()
    assert log.outcome == "conflict"


@pytestmark_db
async def test_a_post_no_longer_on_the_board_is_answered_free(db, user, model):
    x = make_x_connection(db, user)
    db.commit()
    state = _state(user, x, _card(x))
    state[TURN_POST_IDS_KEY] = [str(uuid.uuid4())]

    assert await _click(state) == "That post isn't in this chat anymore."
    assert _rows(db, user) == []


# --- the credit under a Stop (F04, F05) ---------------------------------------------------- #


@pytestmark_db
@pytest.mark.parametrize(("first", "late"), [("failed", "success"), ("success", "failed")])
async def test_the_first_terminal_status_wins_and_the_caller_reads_it(db, user, first, late):
    from app.services import assistant_credit

    reservation = assistant_credit.reserve(db, user)
    assert assistant_credit.settle_sync(reservation, user.id, first) == first
    assert assistant_credit.settle_sync(reservation, user.id, late) == first
    [row] = _rows(db, user)
    assert row.status == first


@pytestmark_db
async def test_a_reserve_cancelled_while_it_waits_releases_the_row_it_makes(db, user, monkeypatch):
    import asyncio
    import threading

    from app.services import assistant_credit

    entered, go, finished = threading.Event(), threading.Event(), threading.Event()
    real = assistant_credit.reserve

    def slow_reserve(session, who, **kw):  # waits as on the advisory lock, then commits its row
        entered.set()
        go.wait(5)
        try:
            return real(session, who, **kw)
        finally:
            finished.set()

    monkeypatch.setattr(assistant_credit, "reserve", slow_reserve)
    task = asyncio.ensure_future(assistant_credit.reserve_cancel_safe(user.id))
    await asyncio.to_thread(entered.wait, 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    go.set()
    await asyncio.to_thread(finished.wait, 5)
    for _ in range(50):  # the thread's own release follows its reserve
        rows = _rows(db, user)
        if rows and rows[0].status != "pending":
            break
        await asyncio.sleep(0.05)
    [row] = _rows(db, user)
    assert row.status == "failed"


@pytestmark_db
async def test_a_stop_claimed_first_keeps_the_write_thread_from_writing(db, user):
    from app.services import assistant_credit

    x = make_x_connection(db, user)
    draft = make_post(db, user, content="i has a typo. and more", social_connection_id=x.id)
    db.commit()
    card = _card(x, draft=draft)
    state = _state(user, x, card)
    captured, _rules = fp._prepare(str(user.id), card)
    reservation = assistant_credit.reserve(db, user)
    settlement = fp._Settlement()
    assert settlement.claim("stop")
    fp._settle(reservation, str(user.id), "failed", "stopped")

    after = {**card, "post": "I have a typo. And more."}
    assert fp._write(str(user.id), state, card, after, captured, reservation, settlement) is None

    db.expire_all()
    assert db.get(Post, draft.id).content == "i has a typo. and more"
    assert [r.status for r in _rows(db, user)] == ["failed"]


@pytestmark_db
async def test_an_unsaved_card_is_charged_only_once_staged(db, user, model, monkeypatch):
    _calls, answers = model
    x = make_x_connection(db, user)
    db.commit()
    answers["i has a typo. and more"] = "I have a typo. And more."

    def stage_fails(*_a, **_k):
        raise RuntimeError("staging failed")

    monkeypatch.setattr(fp, "_stage", stage_fails)
    state = _state(user, x, _card(x))

    with pytest.raises(RuntimeError):
        await _click(state)
    assert [r.status for r in _rows(db, user)] == ["failed"]


@pytestmark_db
async def test_a_write_that_raises_before_its_commit_releases_the_credit(db, user, model, monkeypatch):
    """The write thread owns the claim: it releases the credit itself, or it stays pending."""
    from app.services.sessions import format_write

    _calls, answers = model
    x = make_x_connection(db, user)
    draft = make_post(db, user, content="i has a typo. and more", social_connection_id=x.id)
    db.commit()
    answers["i has a typo. and more"] = "I have a typo. And more."

    def lock_timeout(*_a, **_k):
        raise RuntimeError("lock timeout")

    monkeypatch.setattr(format_write, "write_formatted", lock_timeout)
    state = _state(user, x, _card(x, draft=draft))

    with pytest.raises(RuntimeError):
        await _click(state)
    assert "_pending_update:p1" not in state
    db.expire_all()
    assert db.get(Post, draft.id).content == "i has a typo. and more"
    assert [r.status for r in _rows(db, user)] == ["failed"]


@pytestmark_db
@pytest.mark.parametrize(("answer", "status"), [("raise", "failed"), ("same", "free")])
async def test_the_loops_own_settle_survives_a_cancel_at_its_thread_hop(db, user, model, monkeypatch, answer, status):
    """A model error (failed) or a post already fine (free): the loop's claim settles with no
    thread hop a Stop could cancel before it starts."""
    import asyncio

    _calls, answers = model
    x = make_x_connection(db, user)
    db.commit()
    if answer == "raise":
        answers["raise"] = RuntimeError("model down")
    real = asyncio.to_thread

    async def cancelled_settle_hop(func, *args, **kwargs):
        if func is fp._settle:
            raise asyncio.CancelledError()
        return await real(func, *args, **kwargs)

    monkeypatch.setattr(fp.asyncio, "to_thread", cancelled_settle_hop)
    state = _state(user, x, _card(x))

    await _click(state)
    assert [r.status for r in _rows(db, user)] == [status]


# --- fix round 1: the credit rides on the draft write's own commit ---------- #
@pytestmark_db
async def test_a_process_killed_after_the_draft_commit_has_charged_it(db, user, monkeypatch):
    """The settle after the write never runs (the worker died there): the reservation is
    already ``success``, committed with the formatted draft — never a pending row left to
    age out free."""
    from app.services import assistant_credit

    x = make_x_connection(db, user)
    draft = make_post(db, user, content="i has a typo. and more", social_connection_id=x.id)
    db.commit()
    card = _card(x, draft=draft)
    state = _state(user, x, card)
    captured, _rules = fp._prepare(str(user.id), card)
    reservation = assistant_credit.reserve(db, user)
    monkeypatch.setattr(fp, "_settle", lambda *a, **k: None)  # killed before it

    after = {**card, "post": "I have a typo. And more."}
    result = fp._write(str(user.id), state, card, after, captured, reservation, fp._Settlement())
    assert result.ok
    db.expire_all()
    assert db.get(Post, draft.id).content == "I have a typo. And more."
    assert [r.status for r in _rows(db, user)] == ["success"]


@pytestmark_db
async def test_a_refused_write_commits_no_charge(db, user, monkeypatch):
    from app.services import assistant_credit
    from app.services.sessions import card_change, format_write

    x = make_x_connection(db, user)
    draft = make_post(db, user, content="i has a typo. and more", social_connection_id=x.id)
    db.commit()
    card = _card(x, draft=draft)
    captured, _rules = fp._prepare(str(user.id), card)
    reservation = assistant_credit.reserve(db, user)
    monkeypatch.setattr(format_write, "write_formatted",
                        lambda *a, **k: card_change.CardChangeResult(card_change.CARD_CHANGED))
    monkeypatch.setattr(fp, "_settle", lambda *a, **k: None)
    fp._write(str(user.id), _state(user, x, card), card, {**card, "post": "x"}, captured, reservation,
              fp._Settlement())
    assert [r.status for r in _rows(db, user)] == ["pending"]  # the settle's to release


@pytestmark_db
async def test_a_stop_during_an_agent_turns_draft_write_settles_after_it_and_charges_it(db, user, monkeypatch):
    """Inside an agent turn the turn's bill pays: a Stop's release (close_bill_now) waits for
    the draft write it cut the turn off from, which commits the charge with the text."""
    import threading

    from app.agents.graph import format_turn
    from app.services import assistant_credit
    from app.services.sessions import format_write

    x = make_x_connection(db, user)
    draft = make_post(db, user, content="i has a typo. and more", social_connection_id=x.id)
    db.commit()
    card = _card(x, draft=draft)
    state = _state(user, x, card)
    captured, _rules = fp._prepare(str(user.id), card)
    bill_id = str(assistant_credit.reserve(db, user))
    bill = {"turn": "t1", "id": bill_id, "changed": 0, "failed": 0, "before": [], "after": []}

    writing, release = threading.Event(), threading.Event()
    real = format_write.write_formatted

    def slow_write(*a, **k):
        writing.set()
        assert release.wait(5)
        return real(*a, **k)

    monkeypatch.setattr(format_write, "write_formatted", slow_write)
    after = {**card, "post": "I have a typo. And more."}
    writer = threading.Thread(target=fp._write, args=(str(user.id), state, card, after, captured, None,
                                                       fp._Settlement()),
                              kwargs={"charges": bill_id, "done": fp._write_started(bill_id)})
    writer.start()
    assert writing.wait(5)
    settler = threading.Thread(target=format_turn._settle_and_log, args=(bill, str(user.id), "s-format", True))
    settler.start()  # the Stop's release, handed to a thread while the write still runs
    settler.join(0.3)
    assert settler.is_alive()  # it waits for the write
    release.set()
    writer.join(5)
    settler.join(5)
    db.expire_all()
    assert db.get(Post, draft.id).content == "I have a typo. And more."
    [row] = _rows(db, user)
    assert row.status == "success"
    assert db.query(AssistantEditLog).filter(AssistantEditLog.request_id == row.id).one().outcome == "changed"


# --- fix round 2: a write still running past the turn's wait is never left free ------- #
def _blocked_write(monkeypatch):
    import threading

    from app.services.sessions import format_write

    writing, release = threading.Event(), threading.Event()
    real = format_write.write_formatted

    def slow_write(*a, **k):
        writing.set()
        assert release.wait(10)
        return real(*a, **k)

    monkeypatch.setattr(format_write, "write_formatted", slow_write)
    return writing, release


@pytestmark_db
async def test_a_draft_write_running_past_the_wait_keeps_the_reservation_and_charges_it_once(
        db, user, monkeypatch):
    """The Stop's settle waits a bounded time; a write still holding its row lock past it
    then commits. The reservation stays pending meanwhile, so the write charges it: exactly
    one charge with the draft, never a formatted draft with a released credit."""
    import functools
    import threading

    from app.agents.graph import format_turn
    from app.services import assistant_credit

    x = make_x_connection(db, user)
    draft = make_post(db, user, content="i has a typo. and more", social_connection_id=x.id)
    db.commit()
    card = _card(x, draft=draft)
    captured, _rules = fp._prepare(str(user.id), card)
    bill_id = str(assistant_credit.reserve(db, user))
    bill = {"turn": "t1", "id": bill_id, "changed": 0, "failed": 0, "before": [], "after": []}
    writing, release = _blocked_write(monkeypatch)
    monkeypatch.setattr(fp, "wait_writes", functools.partial(fp.wait_writes, timeout=0.2))

    writer = threading.Thread(target=fp._write, args=(str(user.id), _state(user, x, card), card,
                                                       {**card, "post": "I have a typo. And more."},
                                                       captured, None, fp._Settlement()),
                              kwargs={"charges": bill_id, "done": fp._write_started(bill_id)})
    writer.start()
    assert writing.wait(5)
    format_turn._settle_and_log(bill, str(user.id), "s-format", True)  # the wait times out
    db.expire_all()
    assert [r.status for r in _rows(db, user)] == ["pending"]  # not released under the write
    release.set()
    writer.join(10)
    db.expire_all()
    assert db.get(Post, draft.id).content == "I have a typo. And more."
    assert [r.status for r in _rows(db, user)] == ["success"]


@pytestmark_db
async def test_a_draft_write_whose_reservation_was_released_meanwhile_writes_nothing(db, user, monkeypatch):
    """The charge is confirmed in the write's own transaction: a reservation another path
    already released rolls the draft write back."""
    import threading

    from app.services import assistant_credit

    x = make_x_connection(db, user)
    draft = make_post(db, user, content="i has a typo. and more", social_connection_id=x.id)
    db.commit()
    card = _card(x, draft=draft)
    captured, _rules = fp._prepare(str(user.id), card)
    bill_id = str(assistant_credit.reserve(db, user))
    writing, release = _blocked_write(monkeypatch)
    out = {}

    def run():
        out["result"] = fp._write(str(user.id), _state(user, x, card), card,
                                  {**card, "post": "I have a typo. And more."}, captured, None,
                                  fp._Settlement(), charges=bill_id)

    writer = threading.Thread(target=run)
    writer.start()
    assert writing.wait(5)
    # Released meanwhile, as a Stop's settle does.
    assert assistant_credit.settle_sync(uuid.UUID(bill_id), user.id, "failed", "stopped") == "failed"
    release.set()
    writer.join(10)
    db.expire_all()
    assert db.get(Post, draft.id).content == "i has a typo. and more"
    # Never charged. (The test's sessions share one connection, so the write's rollback also
    # undoes the release here; on separate connections the row stays ``failed``.)
    assert [r.status for r in _rows(db, user)] != ["success"]
    assert out["result"].code == fp.CHARGE_RELEASED


@pytestmark_db
async def test_two_drafts_formatted_in_one_turn_both_land_on_its_one_charge(db, user):
    """The turn's bill pays for every draft its format writes: the second write finds the
    charge already confirmed (success) and still writes."""
    from app.services import assistant_credit

    x = make_x_connection(db, user)
    a = make_post(db, user, content="i has a typo. and more", social_connection_id=x.id)
    b = make_post(db, user, content="you has a typo. and more", social_connection_id=x.id)
    db.commit()
    bill_id = str(assistant_credit.reserve(db, user))
    for draft, text in ((a, "I have a typo. And more."), (b, "You have a typo. And more.")):
        card = _card(x, text=draft.content, draft=draft)
        captured, _rules = fp._prepare(str(user.id), card)
        result = fp._write(str(user.id), _state(user, x, card), card, {**card, "post": text}, captured, None,
                           fp._Settlement(), charges=bill_id)
        assert result.ok
    db.expire_all()
    assert db.get(Post, a.id).content == "I have a typo. And more."
    assert db.get(Post, b.id).content == "You have a typo. And more."
    assert [r.status for r in _rows(db, user)] == ["success"]
