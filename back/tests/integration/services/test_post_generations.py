"""A post generation's claim, status and money: the idempotent claim and its
take-over, what each end bills, its formats and images, and ``max_credits`` at every gate. No model."""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest

from app.models.agent_request import AgentRequest
from app.models.image_generation import ImageGeneration
from app.models.post_generation import PostGeneration
from app.plans import CREDIT_COST_POST_ASSISTANT, turn_total
from app.services import assistant_credit, generation_scope, post_generations as pg, turn_credits as tc
from app.services.images import jobs
from app.services.images.models import IMAGE_MODELS
from app.services.plan_limits import BudgetExceeded, LimitExceeded
from app.services.studio_placement import place
from app.services.turn_finish import bill_turn
from tests.factories import make_credit_purchase, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.support.generations import (
    POST,
    act,
    board_post,
    ends,
    formats_of,
    make_generation,
    receipts_of,
    running,
    text_row,
)
from tests.unit.mcp._media_support import encoded, store  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration

NANO = IMAGE_MODELS["google/gemini-nano-banana-3"]
PHOTO = {"photo:1": {"part": "photos"}}
DRAFTS = {"kind": "drafts"}


@pytest.fixture(autouse=True)
def _redis(fake_redis):  # noqa: F811
    return fake_redis


@pytest.fixture()
def user(db):
    funded = make_user(db)
    make_credit_purchase(db, funded, credits=200)
    db.commit()
    return funded


@pytest.fixture()
def conn(db, user):
    return make_x_connection(db, user, platform_user_id="1", platform_username="me")


@pytest.fixture()
def drawn(monkeypatch):
    from app.services.images import generate

    monkeypatch.setattr(generate, "call_provider", lambda *a, **kw: generate.ProviderImage(
        data=encoded("PNG", (64, 64)), cost_usd=Decimal("0.0391")))


def _save(db, user, conn, *posts):
    return place(db, user, {"social_connection_id": str(conn.id), "posts": []}, posts, DRAFTS)


def _image(db, user, post=None, **over):
    return jobs.request_generation(db, user, **{
        "post_id": post.id if post is not None else None, "segment_id": None, "prompt": "a lime", "model_id": NANO.id,
        "aspect": "1:1", "idempotency_key": uuid.uuid4(), **({} if post is not None else {"target": "library"}), **over})


# ── The claim ────────────────────────────────────────────────────────────────


def test_the_same_key_and_payload_is_the_same_generation_and_another_payload_conflicts(db, user):
    first = pg.claim(db, user.id, created_via="mcp", payload={"request": "a"}, client_key="k")
    again = pg.claim(db, user.id, created_via="mcp", payload={"request": "a"}, client_key="k")
    assert first.owned and not again.owned and again.generation.id == first.generation.id
    with pytest.raises(pg.IdempotencyConflict) as exc:
        pg.claim(db, user.id, created_via="mcp", payload={"request": "b"}, client_key="k")
    assert exc.value.code == "idempotency_conflict"
    # Another user's key, and no key at all, are their own.
    assert pg.claim(db, make_user(db).id, created_via="mcp", payload={"request": "b"}, client_key="k").owned
    assert pg.claim(db, user.id, created_via="api", payload={"request": "a"}).owned
    assert pg.claim(db, user.id, created_via="api", payload={"request": "a"}).owned


def _age(db, row):
    row.claimed_at -= timedelta(seconds=pg.CLAIM_GRACE_S + 1)
    db.commit()


def _claim(db, user, key="k"):
    return pg.claim(db, user.id, created_via="mcp", payload={"request": "a"}, client_key=key)


@pytest.mark.parametrize("queued", [False, True])
def test_a_claim_whose_process_died_before_dispatch_is_taken_over_once(db, user, queued):
    dead = _claim(db, user)
    if queued:  # it died between its row and the queue
        pg.begin_dispatch(db, dead.generation.id, dead.token, "s1")
    assert not _claim(db, user).owned and not pg.stalled(db, dead.generation)  # still its own process's
    _age(db, dead.generation)
    assert pg.stalled(db, dead.generation)
    taker = _claim(db, user)
    assert taker.owned and taker.generation.id == dead.generation.id
    assert not _claim(db, user).owned  # the second retry finds it taken
    with pytest.raises(pg.NotDispatchable):  # the dead one wakes up: its token dispatches nothing
        pg.begin_dispatch(db, dead.generation.id, dead.token, "s2")
    task = pg.begin_dispatch(db, taker.generation.id, taker.token, "s3")
    assert task == dead.generation.task_id  # one task id, so one queue record and one bill
    with pytest.raises(pg.NotDispatchable):
        pg.begin_dispatch(db, taker.generation.id, taker.token, "s3")


def test_a_claim_whose_turn_was_queued_is_never_dispatched_again(db, user, fake_redis):  # noqa: F811
    from app.services.turn_queue import state_key

    row = _claim(db, user).generation
    _age(db, row)
    fake_redis.hset(state_key(row.task_id), "state", "queued")
    assert not _claim(db, user).owned and not pg.stalled(db, row)
    fake_redis.delete(state_key(row.task_id))
    db.add(AgentRequest(user_id=user.id, session_id="s1", status="noop", task_id=row.task_id))
    db.commit()
    assert not _claim(db, user).owned


def test_a_refused_request_frees_its_key_and_is_uncharged(db, user):
    first = _claim(db, user)
    assert pg.refuse(db, first.generation.id, "post_status")
    db.refresh(first.generation)
    assert (first.generation.status, first.generation.refusal_code) == ("failed", "post_status")
    assert pg.credits(db, first.generation)["total"] == 0
    corrected = pg.claim(db, user.id, created_via="mcp", payload={"request": "b"}, client_key="k")
    assert corrected.owned
    pg.begin_dispatch(db, corrected.generation.id, corrected.token, "s1")
    assert not pg.refuse(db, corrected.generation.id, "late")  # its turn is queued


# ── What each end bills ──────────────────────────────────────────────────────


async def test_a_saved_post_bills_the_turn_as_any_and_succeeds(db, user, conn):
    row, state = make_generation(db, user), {}
    with running(user, row):
        await act(state, {**POST, **PHOTO})
        _save(db, user, conn, board_post(1, conn))
    ended = ends(db, user, row, state)
    parts = {"posts": 1, "photos": 1}
    assert text_row(db, row).status == "success"
    assert pg.credits(db, ended) == {"text": turn_total(parts), "images": 0.0, "total": turn_total(parts)}
    assert (ended.status, ended.started_at is not None, ended.finished_at is not None) == ("succeeded", True, True)
    (draft,) = pg.drafts_of(db, row.id)
    assert draft["kind"] == "created"


@pytest.mark.parametrize("how, merged, status, ended_as", [
    ("a reply alone", True, "success", "needs_input"),
    ("stopped", False, "success", "failed"),  # turn_finish.stopped_status after a photo
    ("stopped", False, "cancelled", "failed"),
    ("failed", False, "failed", "failed"),
    ("worker lost", False, "success", "failed"),  # agent_orphan_rescue / turn_recovery after a photo
])
async def test_nothing_saved_bills_nothing_photos_read_or_not(db, user, how, merged, status, ended_as):
    row, state = make_generation(db, user), {}
    with running(user, row):
        await act(state, PHOTO)
    ended = ends(db, user, row, state, merged=merged, status=status, network_versions=2)
    assert text_row(db, row).status != "success" and pg.credits(db, ended)["total"] == 0
    assert ended.status == ended_as and pg.drafts_of(db, row.id) == []


async def test_a_worker_that_died_after_its_first_save_is_billed_once_for_that(db, user, conn):
    """Three posts reserved and written, one saved: its price, the photo's, never the batch's."""
    row, state = make_generation(db, user), {}
    batch = {f"post:{n}": {"part": "posts"} for n in range(3)}
    with running(user, row):
        await act(state, {**batch, **PHOTO})
        _save(db, user, conn, board_post(1, conn))
    ended = ends(db, user, row, merged=False, status="failed", parts={})
    assert ended.status == "partial"
    assert pg.credits(db, ended)["text"] == turn_total({"posts": 1, "photos": 1})
    # The sweep finds it again, and so does a late merge: one row, the first end.
    again = ends(db, user, row, merged=True, parts={"posts": 3})
    assert again.status == "partial" and pg.credits(db, again)["text"] == turn_total({"posts": 1, "photos": 1})


async def test_a_worker_that_died_after_a_reply_tos_edit_is_billed_for_the_edit(db, user, conn):
    from app.services.studio_drafts import update_session_draft

    post = board_post(1, conn)
    first, state = make_generation(db, user), {}
    with running(user, first):
        await act(state, POST)
        _results, saved = _save(db, user, conn, post)
    ends(db, user, first, state)
    draft = _draft(db, saved)
    edit = make_generation(db, user, payload={"reply": "shorter"}, parent_id=first.id)
    with running(user, edit):
        await act({}, {})
        update_session_draft(db, user, {}, {**post, "post": "Tea"}, draft)
    ended = ends(db, user, edit, merged=False, status="failed")
    assert (ended.status, ended.parent_id) == ("partial", first.id)
    assert pg.credits(db, ended)["text"] == turn_total()
    (shown,) = pg.drafts_of(db, edit.id)
    assert shown == {"post_id": draft.id, "kind": "updated"}


def _draft(db, saved):
    from app.models.post import Post

    return db.get(Post, uuid.UUID(next(iter(saved.values()))))


async def test_consecutive_replies_bill_their_own_and_a_web_draft_between_is_no_ones(db, user, conn):
    from app.services.studio_drafts import save_session_post

    rows = []
    for n in (1, 2):
        row, state = make_generation(db, user, parent_id=rows[0].id if rows else None), {}
        with running(user, row):
            await act(state, {f"post:{n}": {"part": "posts"}})
            _save(db, user, conn, board_post(n, conn))
        ends(db, user, row, state)
        rows.append(row)
        web = save_session_post(db, user, {}, board_post(10 + n, conn)).post  # the user's own, in the same chat
    drafts = [pg.drafts_of(db, r.id) for r in rows]
    assert [len(d) for d in drafts] == [1, 1] and drafts[0] != drafts[1]
    assert web.id not in {d["post_id"] for per in drafts for d in per}
    assert [pg.credits(db, r)["total"] for r in rows] == [turn_total({"posts": 1})] * 2


async def test_a_turn_of_no_generation_is_billed_as_before(db, user):
    """The web chat: a photo read and nothing saved is billed; a stopped one too."""
    for merged in (True, False):
        task = str(uuid.uuid4())
        assert bill_turn(task, str(user.id), "web", status="success", parts={"photos": 1}, merged=merged)
        row = db.query(AgentRequest).filter(AgentRequest.task_id == task).one()
        assert row.status == "success" and float(row.credits) == turn_total({"photos": 1})


# ── Formats ──────────────────────────────────────────────────────────────────


def test_a_format_only_create_is_charged_its_format_and_no_text(db, user, conn):
    row = make_generation(db, user)
    with running(user, row):
        reservation = assistant_credit.reserve(db, user)
        assert assistant_credit.finish(db, reservation, "success") == "pending"  # nothing is saved yet
        _save(db, user, conn, board_post(1, conn))
    ended = ends(db, user, row, status="noop")
    assert formats_of(db, row) == ["success"] and text_row(db, row).status == "noop"
    assert pg.credits(db, ended) == {"text": float(CREDIT_COST_POST_ASSISTANT), "images": 0.0,
                                     "total": float(CREDIT_COST_POST_ASSISTANT)}
    assert ended.status == "succeeded"


@pytest.mark.parametrize("merged", [True, False])
def test_a_placement_that_failed_after_its_format_charges_nothing(db, user, merged):
    row = make_generation(db, user)
    with running(user, row):
        assistant_credit.finish(db, assistant_credit.reserve(db, user), "success")
    ended = ends(db, user, row, merged=merged, status="noop" if merged else "failed")
    assert formats_of(db, row) == ["failed"] and pg.credits(db, ended)["total"] == 0
    assert ended.status == ("needs_input" if merged else "failed")


def test_a_worker_that_died_after_a_formatted_save_is_charged_the_format_alone(db, user, conn):
    row = make_generation(db, user)
    with running(user, row):
        reservation = assistant_credit.reserve(db, user)
        _save(db, user, conn, board_post(1, conn))
    ended = ends(db, user, row, merged=False, status="failed")  # the format never reached its own settle
    assert formats_of(db, row) == ["success"] and ended.status == "partial"
    assert pg.credits(db, ended)["total"] == CREDIT_COST_POST_ASSISTANT
    assert assistant_credit.finish(db, reservation, "failed") == "success"  # the first end holds


def test_a_format_outside_a_generation_keeps_its_own_end(db, user):
    assert assistant_credit.finish(db, assistant_credit.reserve(db, user), "success") == "success"


# ── Images ───────────────────────────────────────────────────────────────────


# ── max_credits ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("status,left", [("pending", False), ("success", False), ("failed", True)])
def test_a_format_it_wrote_is_something_done(db, user, status, left):
    from app.models.assistant_request import AssistantRequest

    row = make_generation(db, user, client_key="k", max_credits=1)
    with running(user, row):
        db.add(AssistantRequest(user_id=user.id, status=status, model="m", generation_id=row.id))
        db.commit()
        pg.note_refusal("budget_exceeded", 5, 1)
    assert pg.undone(ends(db, user, row, {}, status="noop")) is left


def test_an_edit_of_a_draft_scheduled_meanwhile_is_refused_and_changes_nothing(db, user, conn):
    from app.services.coded_http_error import CodedHTTPException
    from app.services.studio_drafts import update_session_draft

    row = make_generation(db, user)
    with running(user, row):
        _results, saved = _save(db, user, conn, board_post(1, conn))
    draft = _draft(db, saved)
    ends(db, user, row)
    chat = {"social_connection_id": str(conn.id)}
    board = board_post(1, conn, text="Rewritten", saved_draft_id=str(draft.id))
    draft.status = "scheduled"
    db.commit()
    before = draft.content
    edit = make_generation(db, user, parent_id=row.id)
    with running(user, edit), pytest.raises(CodedHTTPException) as exc:
        update_session_draft(db, user, chat, board, draft)
    assert exc.value.code == "post_status_changed" and exc.value.fields == {"status": "scheduled"}
    db.rollback()
    ended = ends(db, user, edit, status="noop")
    db.refresh(draft)
    assert (draft.content, draft.status) == (before, "scheduled") and receipts_of(db, edit) == [] and pg.credits(db, ended)["total"] == 0


async def test_an_image_asked_before_any_text_leaves_room_for_the_message(db, user):
    row = make_generation(db, user, max_credits=NANO.price_credits + turn_total() - 1)
    with running(user, row), pytest.raises(BudgetExceeded):
        _image(db, user)
    row = make_generation(db, user, max_credits=NANO.price_credits + turn_total())
    with running(user, row):
        assert _image(db, user)[1]


def test_max_credits_of_one_generation_holds_nothing_outside_it(db, user):
    make_generation(db, user, max_credits=0)
    assert generation_scope.current() is None and pg.over_budget(db, 50, message=True) is None
    assert _image(db, user)[1]
    assistant_credit.reserve(db, user)


# ── The erasure ──────────────────────────────────────────────────────────────


def test_the_generations_go_with_the_account(db, user, conn):
    from app.models.post_generation import PostGenerationPost
    from app.services.user_deletion import purge_user_data

    row = make_generation(db, user)
    with running(user, row):
        _save(db, user, conn, board_post(1, conn))
        assistant_credit.reserve(db, user)
    purge_user_data(db, user)
    assert db.query(PostGeneration).count() == db.query(PostGenerationPost).count() == 0


def test_the_users_words_go_with_the_retention_window(db, user):
    from app.tasks.retention import RETENTION_DAYS, clear_post_generation_requests

    old, fresh = make_generation(db, user), make_generation(db, user)
    old.created_at -= timedelta(days=RETENTION_DAYS + 1)
    db.commit()
    cutoff = fresh.created_at - timedelta(days=RETENTION_DAYS)
    assert clear_post_generation_requests(db, cutoff) == 1
    db.expire_all()
    assert (old.request, fresh.request) == ({}, {"request": "one post"})
    assert clear_post_generation_requests(db, cutoff) == 0
