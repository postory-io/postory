"""`POST /{id}/messages` — the chat's money path.

It spends credits and takes a slot out of the
`CHAT_MAX_CONCURRENT` pool. Everything here is about who gets charged, who gets
dispatched, and whether the slot comes back. (`POST /{id}/quick-action`, the
second, inline path, was removed: it had no caller .)

The *atomic* concurrency cap is proved separately, with two real connections, in
``test_sessions_routes_concurrency.py`` — a single-threaded test can only show
that the pre-check fires.
"""

from __future__ import annotations

import pytest

from app.models.agent_request import AgentRequest
from app.services.task_redis import CHAT_MAX_CONCURRENT
from tests.factories import auth_headers, make_user, make_x_connection
from tests.factories.credits import make_credit_purchase
from tests.factories.adk_sessions import (  # noqa: F401  (fixture import)
    fake_adk,
    make_session_state,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration

@pytest.fixture(autouse=True)
def _graph_dispatch(monkeypatch):
    """Every turn here dispatches the graph task: a local stack's back/.env may turn
    the canned Studio turn on (``settings.studio_stub_turn``), and this file is
    about the real dispatch."""
    from app.config import settings

    monkeypatch.setattr(settings, "studio_stub_turn", False)


@pytest.fixture()
def user(db):
    """A FUNDED account, overriding the empty-ledger default.

    Post-sunset the plan allowance is 0 and everything is paid from the extra
    -credit ledger, so an unfunded account cannot send a chat message — every
    test in this file would 429 before reaching the thing it is actually
    about. The out-of-credits wall is tested below with a bare account.
    """
    from tests.factories import make_user

    user = make_user(db)
    make_credit_purchase(db, user)
    return user

@pytest.fixture()
def dispatched(monkeypatch):
    """Record the queued turns instead of pushing them to Redis."""
    from tests.support.turns import record_turns

    return record_turns(monkeypatch)


def _rows(db, session_id):
    return db.query(AgentRequest).filter(AgentRequest.session_id == session_id).all()


# --------------------------------------------------------------------------- #
# POST /{session_id}/messages
# --------------------------------------------------------------------------- #
def test_a_recreate_button_turn_with_several_posts_selected_is_refused_before_anything(
    client, db, fake_adk, user, as_user, fake_redis, dispatched
):
    """``intent: "recreate"`` with no single post selected replaces the whole board; with several
    ticked (an older tab, a race) the send is refused: no turn, no row, nothing written."""
    from tests.factories.adk_sessions import make_session_post

    a, b, c = make_session_post(), make_session_post(), make_session_post()
    sid = fake_adk.seed(user.id, state=make_session_state(
        posts=[a, b, c], selected_post_id=None, selected_post_ids=[a["id"], c["id"]]))
    before = len(fake_adk.append_calls)

    response = client.post(
        f"/api/sessions/{sid}/messages", json={"message": "Recreate", "intent": "recreate"}, headers=as_user
    )

    assert response.status_code == 409
    assert response.json()["code"] == "recreate_several_selected"
    assert dispatched == [] and _rows(db, sid) == []
    assert len(fake_adk.append_calls) == before
    assert [p["id"] for p in fake_adk.raw_state(user.id, sid)["posts"]] == [a["id"], b["id"], c["id"]]


def test_send_message_dispatches_the_task_with_the_client_chosen_id(
    client, fake_adk, user, as_user, fake_redis, dispatched
):
    """The returned `task_id` IS the Celery task id — the FE polls on it, so a
    mismatch makes every run look permanently pending. The flags written into
    state are what the graph reads to decide enrichment."""
    sid = fake_adk.seed(user.id, state=make_session_state(
        models={"slug": "sonnet", "name": "Sonnet", "picked": True}))

    body = client.post(
        f"/api/sessions/{sid}/messages", json={"message": "write a post"}, headers=as_user
    ).json()

    assert len(dispatched) == 1
    call = dispatched[0]
    assert call["args"] == [sid, str(user.id), "write a post", "sonnet"]
    assert call["task_id"] == body["task_id"]

    state = fake_adk.raw_state(user.id, sid)
    assert state["_user_id"] == str(user.id)
    assert state["_enrichment_allowed"] is True
    assert fake_redis.get(f"task:session:{sid}") == body["task_id"]


def test_with_the_dev_stub_on_only_a_structured_plan_or_a_button_runs_the_graph(
    client, fake_adk, user, as_user, fake_redis, dispatched, monkeypatch
):
    """A local stack's ``studio_stub_turn``: a ``stub:`` + JSON plan and a button no
    model reads go to the real graph task; any other message runs the canned writer
    inline (``services/sessions/stub_turn.py``)."""
    from app.config import settings
    from app.services.sessions import stub_turn

    canned: list[str] = []

    async def fake_stub_turn(db, current_user, session_id, message, *, generation=None):
        canned.append(message)

    monkeypatch.setattr(settings, "studio_stub_turn", True)
    monkeypatch.setattr(stub_turn, "run_stub_turn", fake_stub_turn)
    plan = 'stub:{"intent": "SCHEDULE", "plan": {"operations": [{"action": "show_slots"}]}}'
    for payload in ({"message": "write a post about tea"}, {"message": plan},
                    {"message": "", "intent": "archive_posts", "offer_id": "o1"}):
        sid = fake_adk.seed(user.id, state=make_session_state())
        assert client.post(f"/api/sessions/{sid}/messages", json=payload, headers=as_user).status_code == 200

    assert canned == ["write a post about tea"]
    assert [call["args"][2] for call in dispatched] == [plan, ""]


@pytest.mark.parametrize("model, picked", [
    ({"slug": "sonnet", "name": "Sonnet"}, False),
    ({"slug": "sonnet", "name": "Sonnet", "picked": True}, True),
])
def test_a_turn_stores_whether_the_user_picked_its_model(
    client, fake_adk, user, as_user, fake_redis, dispatched, model, picked
):
    """The in-chat composer sends its model every turn; only a picker choice
    (`picked: true`) is the user's, an older client's bare model not."""
    sid = fake_adk.seed(user.id, state=make_session_state())

    client.post(
        f"/api/sessions/{sid}/messages", json={"message": "write a post", "model": model}, headers=as_user
    )

    assert fake_adk.raw_state(user.id, sid)["models"]["picked"] is picked


def test_a_studio_chat_turn_is_dispatched_with_no_billing_mode(
    client, fake_adk, user, as_user, fake_redis, dispatched
):
    """Every turn bills as a standard generation; the case/question modes left
    with the Account Assistant, so the dispatch carries no billing kwargs."""
    sid = fake_adk.seed(user.id, state=make_session_state())

    client.post(f"/api/sessions/{sid}/messages", json={"message": "x"}, headers=as_user)

    assert "kwargs" not in dispatched[0]


def test_send_message_lets_an_admin_past_an_exhausted_pool(
    client, db, fake_adk, admin, as_admin, fake_redis, dispatched
):
    """Enforcement is off for admins inside `check_credit_limit`; support has
    to be able to reproduce a user's chat on an account with no credits — the
    admin fixture's ledger is empty, which refuses any ordinary account."""
    sid = fake_adk.seed(admin.id, state=make_session_state())

    resp = client.post(
        f"/api/sessions/{sid}/messages", json={"message": "again"}, headers=as_admin
    )
    assert resp.status_code == 200
    assert len(dispatched) == 1
    assert "_is_admin" not in fake_adk.raw_state(admin.id, sid)  # no turn carries a staff flag any more


def test_send_message_rejects_a_second_turn_on_a_running_session(
    client, fake_adk, user, as_user, fake_redis, dispatched
):
    """Double-submit is one click away. A second task on the same session
    would have two writers on one ADK session and bill twice for one turn."""
    sid = fake_adk.seed(user.id, state=make_session_state())
    fake_redis.sadd(f"task:user:{user.id}", sid)
    fake_redis.set(f"task:session:{sid}", "task-live", ex=600)

    resp = client.post(
        f"/api/sessions/{sid}/messages", json={"message": "again"}, headers=as_user
    )
    assert resp.status_code == 409
    assert resp.json()["code"] == "chat_generating"
    assert "already generating" in resp.json()["detail"]
    assert dispatched == []
    assert fake_redis.get(f"task:session:{sid}") == "task-live"


def test_send_message_waits_for_a_cancelled_runs_rescue(
    client, fake_adk, user, as_user, fake_redis, dispatched
):
    """Reproduced 2026-09-23: the cancel frees the slot at once, but
    the revoked run's SIGTERM handler is still writing its rescue into the
    session — a turn sent then ran beside it. The hold refuses it until the
    rescue releases it, and only then."""
    from app.services.task_redis import release_rescue_hold

    sid = fake_adk.seed(user.id, state=make_session_state())
    fake_redis.set(f"task:rescue:{sid}", "task-cancelled", ex=60)

    resp = client.post(f"/api/sessions/{sid}/messages", json={"message": "next"}, headers=as_user)
    assert resp.status_code == 409
    assert resp.json()["code"] == "chat_generating"
    assert "already generating" in resp.json()["detail"]
    assert dispatched == []

    release_rescue_hold(sid, "another-task")  # not the holder: no effect
    assert fake_redis.get(f"task:rescue:{sid}") == "task-cancelled"
    release_rescue_hold(sid, "task-cancelled")
    resp = client.post(f"/api/sessions/{sid}/messages", json={"message": "next"}, headers=as_user)
    assert resp.status_code == 200
    assert len(dispatched) == 1


def test_send_message_rejects_a_turn_over_the_concurrency_cap(
    client, fake_adk, user, as_user, fake_redis, dispatched
):
    """`CHAT_MAX_CONCURRENT` is the only bound on how far the read-then-write
    credit check can be overrun, so the cheap pre-check must refuse a fourth chat
    even before the atomic acquire gets a say."""
    for i in range(CHAT_MAX_CONCURRENT):
        other = f"live-{i}"
        fake_redis.sadd(f"task:user:{user.id}", other)
        fake_redis.set(f"task:session:{other}", f"task-{i}", ex=600)
    sid = fake_adk.seed(user.id, state=make_session_state())

    resp = client.post(
        f"/api/sessions/{sid}/messages", json={"message": "one more"}, headers=as_user
    )
    assert resp.status_code == 409
    assert resp.json()["code"] == "chat_limit_reached"
    assert resp.json()["limit"] == CHAT_MAX_CONCURRENT
    assert str(CHAT_MAX_CONCURRENT) in resp.json()["detail"]
    assert dispatched == []
    assert fake_redis.get(f"task:session:{sid}") is None


def test_send_message_is_refused_before_anything_is_written_while_the_turn_queue_is_full(
    client, fake_adk, user, as_user, fake_redis, dispatched, monkeypatch
):
    from app.services import turn_queue

    monkeypatch.setattr(turn_queue, "has_room", lambda: False)
    sid = fake_adk.seed(user.id, state=make_session_state())

    resp = client.post(f"/api/sessions/{sid}/messages", json={"message": "hello"}, headers=as_user)
    assert (resp.status_code, resp.json()["code"]) == (409, "chat_limit_reached")
    assert dispatched == []
    assert fake_redis.get(f"task:session:{sid}") is None


def test_send_message_prunes_a_slot_whose_task_key_expired(
    client, fake_adk, user, as_user, fake_redis, dispatched
):
    """The user-set entry has no TTL of its own; if the 600s task key expires
    first the slot is leaked forever. This sweep is the only thing reclaiming it."""
    for i in range(CHAT_MAX_CONCURRENT):
        fake_redis.sadd(f"task:user:{user.id}", f"ghost-{i}")  # no task:session key
    sid = fake_adk.seed(user.id, state=make_session_state())

    resp = client.post(
        f"/api/sessions/{sid}/messages", json={"message": "hello"}, headers=as_user
    )
    assert resp.status_code == 200
    assert len(dispatched) == 1
    assert fake_redis.smembers(f"task:user:{user.id}") == {sid}


def test_send_message_reclaims_a_slot_from_an_orphaned_run(
    client, fake_adk, user, as_user, fake_redis, dispatched, monkeypatch
):
    """The API's own ``sync:`` work killed mid-run holds its slot: the prior
    heartbeat plus its expiry proves it died (a turn worker's turn is its recovery's)."""
    rescued = []
    monkeypatch.setattr("app.tasks.agent.rescue_orphaned_agent_task.apply_async", lambda **kw: rescued.append(kw))
    for i in range(CHAT_MAX_CONCURRENT):
        other = f"orphan-{i}"
        fake_redis.sadd(f"task:user:{user.id}", other)
        fake_redis.set(f"task:session:{other}", f"sync:task-{i}", ex=30)  # elapsed 570s
        fake_redis.set(f"task:hbseen:sync:task-{i}", "1", ex=1200)
    sid = fake_adk.seed(user.id, state=make_session_state())

    resp = client.post(
        f"/api/sessions/{sid}/messages", json={"message": "hello"}, headers=as_user
    )
    assert resp.status_code == 200
    assert len(dispatched) == 1
    assert fake_redis.smembers(f"task:user:{user.id}") == {sid}
    assert len(rescued) == CHAT_MAX_CONCURRENT


def test_send_message_reclaims_orphan_but_waits_for_its_rescue(
    client, fake_adk, user, as_user, fake_redis, dispatched, monkeypatch
):
    rescued = []
    monkeypatch.setattr("app.tasks.agent.rescue_orphaned_agent_task.apply_async", lambda **kw: rescued.append(kw))
    sid = fake_adk.seed(user.id, state=make_session_state())
    fake_redis.sadd(f"task:user:{user.id}", sid)
    fake_redis.set(f"task:session:{sid}", "sync:old-task", ex=510)
    fake_redis.set("task:hbseen:sync:old-task", "1", ex=1200)

    first = client.post(f"/api/sessions/{sid}/messages", json={"message": "again"}, headers=as_user)
    assert first.status_code == 409
    assert fake_redis.get(f"task:session:{sid}") is None
    assert rescued == [{"args": [sid, str(user.id), "sync:old-task"]}]

    from app.services.task_redis import release_rescue_hold

    release_rescue_hold(sid, "sync:old-task")
    second = client.post(f"/api/sessions/{sid}/messages", json={"message": "again"}, headers=as_user)
    assert second.status_code == 200
    assert len(dispatched) == 1


def test_send_message_enforces_the_admin_only_mode_on_every_turn(
    client, db, fake_adk, user, as_user, fake_redis, dispatched
):
    """The mode is fixed at creation, so a session created while the account was
    an admin — or before the mode was flagged admin_only — would otherwise keep
    running the admin pipeline. The flag is read from the row, never from state."""
    from app.models.reference import Mode

    db.add(Mode(slug="admin-thing", name="Admin thing", order=900, admin_only=True))
    db.commit()

    sid = fake_adk.seed(
        user.id,
        state=make_session_state(mode={"slug": "admin-thing", "name": "Admin thing"}),
    )

    resp = client.post(
        f"/api/sessions/{sid}/messages", json={"message": "go"}, headers=as_user
    )
    assert resp.status_code == 403
    assert dispatched == []


def test_send_message_ignores_a_connection_owned_by_another_user(
    client, db, fake_adk, user, as_user, second_user, fake_redis, dispatched
):
    """The body carries the account to write as. Accepting a foreign id would
    pull B's bio and writer instructions into A's run and stamp B's account on the
    session for every later turn.

    An unresolvable id now CLEARS the session's account instead of leaving the
    previous one in place. Silently keeping it meant the turn went on writing as
    an account the user had switched away from — the ordinary way here is a
    disconnect in another tab, and the writer's bio, instructions and voice
    corpus all came from the stale account."""
    mine = make_x_connection(db, user)
    theirs = make_x_connection(db, second_user, bio="THEIR PRIVATE BIO")
    sid = fake_adk.seed(
        user.id,
        state=make_session_state(
            social_connection_id=str(mine.id), social_connection_platform="x"
        ),
    )

    resp = client.post(
        f"/api/sessions/{sid}/messages",
        json={"message": "hi", "social_connection_id": str(theirs.id)},
        headers=as_user,
    )
    assert resp.status_code == 200

    state = fake_adk.raw_state(user.id, sid)
    assert state["social_connection_id"] is None
    assert state["_social_connection_data"] is None
    assert "THEIR PRIVATE BIO" not in str(state)


def test_send_message_404s_on_another_users_session(
    client, fake_adk, as_user, second_user, fake_redis, dispatched
):
    """Dispatching into someone else's session would run the agent against
    their content and their credits under the attacker's message."""
    sid = fake_adk.seed(second_user.id, state=make_session_state())

    resp = client.post(
        f"/api/sessions/{sid}/messages", json={"message": "hijack"}, headers=as_user
    )
    assert resp.status_code == 404
    assert dispatched == []
    assert fake_redis.get(f"task:session:{sid}") is None


def test_send_message_during_an_edit_save_is_coded_save_in_progress(
    client, fake_adk, user, as_user, fake_redis, dispatched, monkeypatch
):
    """A send that meets a Studio save still holding the session."""
    from app.services.sessions import chat as chat_service
    from app.services.sessions.errors import EditSaveInProgress

    async def _still_saving(_sid):
        raise EditSaveInProgress()

    monkeypatch.setattr(chat_service, "_wait_for_edit_save", _still_saving)
    sid = fake_adk.seed(user.id, state=make_session_state())

    resp = client.post(f"/api/sessions/{sid}/messages", json={"message": "next"}, headers=as_user)
    assert resp.status_code == 409
    assert resp.json()["code"] == "save_in_progress"
    assert dispatched == []


@pytest.mark.parametrize("main_gone", [False, True])
def test_a_card_saved_while_a_send_waits_for_the_slot_stays_when_the_send_pins_the_board(
    client, db, fake_adk, user, as_user, fake_redis, dispatched, monkeypatch, main_gone
):
    """Edit a card, click Send from it: the save lands after the send read the chat. A send that writes the board —
    the first to pin a chat's posts, or one whose main account was disconnected — writes it as the save left it,
    each post on the account it read before the send."""
    from uuid import uuid4

    from app.services.sessions import chat as chat_service
    from tests.factories.adk_sessions import make_session_post

    kept = str(make_x_connection(db, user).id)
    db.commit()
    main = str(uuid4()) if main_gone else kept
    sid = fake_adk.seed(user.id, state=make_session_state(
        _user_id=str(user.id), social_connection_id=main, social_connection_platform="x",
        social_connection_ids=list(dict.fromkeys([main, kept])), posts=[make_session_post(id="p1", post="old text")],
    ))

    async def _the_save_lands(_sid):
        fake_adk.raw_state(user.id, sid)["posts"][0]["post"] = "new text"

    monkeypatch.setattr(chat_service, "_wait_for_edit_save", _the_save_lands)

    resp = client.post(f"/api/sessions/{sid}/messages", json={"message": "make it shorter"}, headers=as_user)

    assert resp.status_code == 200, resp.text
    state = fake_adk.raw_state(user.id, sid)
    [post] = state["posts"]
    assert post["post"] == "new text" and state["social_connection_id"] == kept
    assert post["social_connection_id"] == (None if main_gone else kept)
    assert bool(post.get("accounts_cleared")) is main_gone
