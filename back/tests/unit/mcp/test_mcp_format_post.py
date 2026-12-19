"""``format_post`` on MCP and ``/api/v1`` — the chat card's Format.

On a real database with only the model faked (``post_format._one_call``): a draft's every
text (thread parts, an account's version) formatted and saved by the ``update_draft`` path,
a text returned and nothing saved, the one charge (an ``assistant_requests`` row at the
assistant's price: ``success`` / ``free`` / ``failed``), a save made meanwhile never
overwritten (``draft_changed``, nothing charged), the refusals before any charge (out of
credits, a scheduled post), and the two REST routes answering the same operation.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastmcp.exceptions import ToolError

from app.mcp import tools_format
from app.models.assistant_edit_log import AssistantEditLog
from app.models.assistant_request import AssistantRequest
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.plans import CREDIT_COST_POST_ASSISTANT
from app.services import api_keys, post_format
from app.services.llm.base import LLMError
from tests.factories import (
    make_credit_purchase,
    make_post,
    make_scheduled_post,
    make_thread_post,
    make_user,
    make_x_connection,
)
from tests.factories.connections import make_threads_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db


@pytest.fixture()
def model(monkeypatch):
    """The formatter's one model call: each text maps to its formatted text (else unchanged)."""
    calls: list = []
    answers: dict = {}

    async def one_call(req, rules, user_id, props=None):
        calls.append((req.post_text, req.quick_action))
        if isinstance(answers.get("raise"), BaseException):
            raise answers["raise"]
        if answers.get("during"):
            answers.pop("during")()
        return {"new_post_text": answers.get(req.post_text)}

    monkeypatch.setattr(post_format, "_one_call", one_call)
    return calls, answers


@pytest.fixture()
def writer(db, monkeypatch, fake_redis):
    user = make_user(db, plan="free")
    make_credit_purchase(db, user, credits=int(CREDIT_COST_POST_ASSISTANT * 10))
    x = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    as_caller(monkeypatch, db, user)
    return user, x


def _rows(db, user) -> list:
    db.expire_all()
    return db.query(AssistantRequest).filter(AssistantRequest.user_id == user.id).all()


def _error(raised) -> dict:
    return json.loads(str(raised.value))


async def test_a_draft_has_every_text_formatted_and_saved_at_the_assistant_price(db, writer, model):
    user, x = writer
    calls, answers = model
    threads = make_threads_connection(db, user)
    post = make_thread_post(db, user, parts=["i has a typo", "part two ok"], social_connection_id=x.id,
                            per_connection_settings={str(threads.id): {"parts_override": ["th one", "th two"]}})
    answers.update({"i has a typo": "I have a typo.", "th two": "Th two."})

    out = await tools_format.format_post(post_id=str(post.id))

    assert out["changed"] is True and out["credits_charged"] == CREDIT_COST_POST_ASSISTANT
    assert out["parts"] == ["I have a typo.", "part two ok"]
    assert out["versions"] == [{"connection_id": str(threads.id), "parts": ["th one", "Th two."]}]
    assert sorted(c[0] for c in calls) == ["i has a typo", "part two ok", "th one", "th two"]
    assert {c[1] for c in calls} == {"fix-format"}
    db.expire_all()
    saved = db.get(Post, post.id)
    assert saved.content == "I have a typo."
    assert [s.content for s in sorted(saved.segments, key=lambda s: s.position)] == ["part two ok"]
    assert saved.per_connection_settings[str(threads.id)]["parts_override"] == ["th one", "Th two."]
    (row,) = _rows(db, user)
    assert row.status == "success"
    log = db.query(AssistantEditLog).filter(AssistantEditLog.request_id == row.id).one()
    assert (log.caller, log.outcome) == ("mcp", "changed")


async def test_nothing_to_change_is_free_and_writes_nothing(db, writer, model):
    user, x = writer
    post = make_post(db, user, content="Already fine.", social_connection_id=x.id)

    out = await tools_format.format_post(post_id=str(post.id), action="grammar")

    assert (out["changed"], out["credits_charged"]) == (False, 0)
    assert model[0] == [("Already fine.", "grammar")]
    (row,) = _rows(db, user)
    assert row.status == "free"


async def test_a_save_made_meanwhile_wins_and_nothing_is_charged(db, writer, model):
    user, x = writer
    _calls, answers = model
    post = make_post(db, user, content="i has a typo", social_connection_id=x.id)

    def calendar_save():
        db.query(Post).filter(Post.id == post.id).update({"content": "The user's newer text"})
        db.flush()

    answers.update({"i has a typo": "I have a typo.", "during": calendar_save})

    with pytest.raises(ToolError) as raised:
        await tools_format.format_post(post_id=str(post.id))

    assert _error(raised)["code"] == "draft_changed"
    db.expire_all()
    assert db.get(Post, post.id).content == "The user's newer text"
    (row,) = _rows(db, user)
    assert row.status == "failed"


async def test_a_draft_deleted_meanwhile_is_not_found_and_free(db, writer, model):
    user, x = writer
    _calls, answers = model
    post = make_post(db, user, content="i has a typo", social_connection_id=x.id)

    def deleted():
        db.query(Post).filter(Post.id == post.id).delete()
        db.flush()

    answers.update({"i has a typo": "I have a typo.", "during": deleted})

    with pytest.raises(ToolError) as raised:
        await tools_format.format_post(post_id=str(post.id))

    assert _error(raised)["code"] == "not_found"
    (row,) = _rows(db, user)
    assert row.status == "failed"


async def test_a_text_comes_back_and_nothing_is_saved(db, writer, model):
    user, _x = writer
    model[1]["hello world how are u"] = "Hello world, how are you?"
    before = db.query(Post).filter(Post.user_id == user.id).count()

    out = await tools_format.format_post(text="hello world how are u", action="format")

    assert out == {"action": "format", "changed": True, "credits_charged": CREDIT_COST_POST_ASSISTANT,
                   "text": "Hello world, how are you?", "acting_as": out["acting_as"]}
    assert db.query(Post).filter(Post.user_id == user.id).count() == before
    (row,) = _rows(db, user)
    assert row.status == "success"


def _out_of_credits(db, user, **_kw):
    from app.services.plan_limits import LimitExceeded

    raise LimitExceeded(code="credit_limit", metric="credits", limit=0, current=0, plan="free",
                        upgrade_message="Out of credits.")


async def test_a_scheduled_post_is_formatted_as_the_web_editor_saves_it_its_time_kept(db, writer, model):
    user, x = writer
    post = make_post(db, user, content="i has a typo", status="scheduled", social_connection_id=x.id)
    when = datetime.now(timezone.utc) + timedelta(days=1)
    delivery = make_scheduled_post(db, user, post, x, scheduled_at=when)
    model[1]["i has a typo"] = "I have a typo."

    out = await tools_format.format_post(post_id=str(post.id))

    assert out["changed"] is True and out["credits_charged"] == CREDIT_COST_POST_ASSISTANT
    db.expire_all()
    saved = db.get(Post, post.id)
    assert (saved.content, saved.status) == ("I have a typo.", "scheduled")
    kept = db.get(ScheduledPost, delivery.id)
    assert (kept.status, kept.scheduled_at) == ("pending", when)


async def test_a_post_being_published_is_refused_before_any_charge(db, writer, model):
    user, x = writer
    post = make_post(db, user, content="i has a typo", status="scheduled", social_connection_id=x.id)
    make_scheduled_post(db, user, post, x, status="publishing")

    with pytest.raises(ToolError) as raised:
        await tools_format.format_post(post_id=str(post.id))

    assert _error(raised)["code"] == "already_publishing"
    assert model[0] == [] and _rows(db, user) == []


async def test_an_archived_post_is_refused_before_any_charge(db, writer, model):
    user, x = writer
    post = make_post(db, user, content="i has a typo", status="archived", social_connection_id=x.id)

    with pytest.raises(ToolError) as raised:
        await tools_format.format_post(post_id=str(post.id))

    assert _error(raised)["code"] == "conflict"
    assert model[0] == [] and _rows(db, user) == []


async def test_a_shared_text_fits_every_account_that_sends_it(db, writer, model):
    """X (280) and Threads (500) share the text: a result past X's cap keeps the original."""
    user, x = writer
    threads = make_threads_connection(db, user)
    # Threads is the primary: its 500 alone would let the result through.
    post = make_post(db, user, content="i has a typo", social_connection_id=threads.id,
                     per_connection_settings={str(x.id): {"target": True}})
    model[1]["i has a typo"] = "I have a typo. " + "x" * 300

    out = await tools_format.format_post(post_id=str(post.id))

    assert (out["changed"], out["credits_charged"], out["kept_over_limit"]) == (False, 0, 1)
    db.expire_all()
    assert db.get(Post, post.id).content == "i has a typo"
    (row,) = _rows(db, user)
    assert row.status == "free"


async def test_nothing_to_change_still_refuses_a_save_or_delete_made_meanwhile(db, writer, model):
    user, x = writer
    _calls, answers = model
    saved = make_post(db, user, content="Already fine.", social_connection_id=x.id)
    gone = make_post(db, user, content="Also fine.", social_connection_id=x.id)

    def calendar_save():
        db.query(Post).filter(Post.id == saved.id).update({"content": "Newer text"})
        db.flush()

    def deleted():
        db.query(Post).filter(Post.id == gone.id).delete()
        db.flush()

    answers["during"] = calendar_save
    with pytest.raises(ToolError) as changed:
        await tools_format.format_post(post_id=str(saved.id))
    answers["during"] = deleted
    with pytest.raises(ToolError) as missing:
        await tools_format.format_post(post_id=str(gone.id))

    assert (_error(changed)["code"], _error(missing)["code"]) == ("draft_changed", "not_found")
    db.expire_all()
    assert db.get(Post, saved.id).content == "Newer text"
    assert [r.status for r in _rows(db, user)] == ["failed", "failed"]


async def test_a_model_failure_releases_the_credit(db, writer, model):
    user, _x = writer
    model[1]["raise"] = LLMError("down")

    with pytest.raises(ToolError) as raised:
        await tools_format.format_post(text="hello")

    assert _error(raised)["code"] == "temporarily_unavailable"
    (row,) = _rows(db, user)
    assert row.status == "failed"


async def test_post_id_or_text_exactly_one(db, writer, model):
    for args in ({}, {"text": "   "}, {"post_id": str(uuid.uuid4()), "text": "x"},
                 {"post_id": str(uuid.uuid4()), "text": "   "}):
        with pytest.raises(ToolError) as raised:
            await tools_format.format_post(**args)
        assert _error(raised)["code"] == "invalid_argument"


# --- /api/v1 ---------------------------------------------------------------------------------- #
async def _post(app, path: str, key: str, body: dict | None = None) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        return await client.post(path, headers={"Authorization": f"Bearer {key}"}, json=body)


async def test_the_two_routes_run_the_same_operation(fastapi_app, db, fake_redis, model):
    user = make_user(db, plan="free")
    make_credit_purchase(db, user, credits=int(CREDIT_COST_POST_ASSISTANT * 10))
    x = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    post = make_post(db, user, content="i has a typo", social_connection_id=x.id)
    _, key = api_keys.create_key(db, user, name="script", scopes=[])
    model[1].update({"i has a typo": "I have a typo.", "hello u": "Hello you."})

    saved = await _post(fastapi_app, f"/api/v1/posts/{post.id}/format", key)
    text = await _post(fastapi_app, "/api/v1/format", key, {"text": "hello u", "action": "grammar"})

    assert saved.status_code == 200, saved.text
    assert saved.json()["parts"] == ["I have a typo."] and saved.json()["post_id"] == str(post.id)
    assert text.status_code == 200, text.text
    assert text.json()["text"] == "Hello you." and text.json()["credits_charged"] == CREDIT_COST_POST_ASSISTANT
    rows = _rows(db, user)
    assert [r.status for r in rows] == ["success", "success"]
    callers = {log.caller for log in db.query(AssistantEditLog).filter(AssistantEditLog.user_id == user.id)}
    assert callers == {"api"}


async def test_rest_refusals_are_problems(fastapi_app, db, fake_redis, model, monkeypatch):
    user = make_user(db, plan="free")
    make_credit_purchase(db, user, credits=int(CREDIT_COST_POST_ASSISTANT * 10))
    x = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    post = make_post(db, user, content="i has a typo", social_connection_id=x.id)
    _, key = api_keys.create_key(db, user, name="script", scopes=[])

    def calendar_save():
        db.query(Post).filter(Post.id == post.id).update({"content": "Newer"})
        db.flush()

    model[1].update({"i has a typo": "I have a typo.", "during": calendar_save})
    conflict = await _post(fastapi_app, f"/api/v1/posts/{post.id}/format", key)
    missing = await _post(fastapi_app, f"/api/v1/posts/{uuid.uuid4()}/format", key)
    monkeypatch.setattr("app.services.plan_limits.check_credit_limit", _out_of_credits)
    broke = await _post(fastapi_app, "/api/v1/format", key, {"text": "hello"})

    assert (conflict.status_code, conflict.json()["code"]) == (409, "draft_changed")
    assert missing.status_code == 404
    assert (broke.status_code, broke.json()["code"]) == (402, "credit_limit")


@pytest.mark.parametrize('surface', ['mcp', 'api'])
@pytest.mark.parametrize('flip_after_reserve', [False, True])
async def test_cold_subscription_format_pins_the_ready_provider_for_reservation_and_every_slot(
    fastapi_app, db, writer, monkeypatch, _no_unmocked_http, surface, flip_after_reserve,
):
    from app.config import settings
    from app.mcp import format_ops
    from app.services.llm import local_ai
    from tests.support.local_ai_bridge import done, turn_on

    user, x = writer
    user.agent_preferences = {'local_subscriptions': {'codex': True}}
    db.commit()
    as_caller(monkeypatch, db, user)
    bridge = turn_on(monkeypatch, _no_unmocked_http)
    bridge.states = {'claude': 'logged_out', 'codex': 'ready'}
    bridge.lines = [done('{"sentences":1,"new_post_text":"Fixed."}',
                         structured={'sentences': 1, 'new_post_text': 'Fixed.'}, model='opaque-model')]
    monkeypatch.setattr(settings, 'assistant_stub_model', False)
    monkeypatch.setattr('app.services.llm.openrouter.track_llm_call', lambda **kw: None)
    assert local_ai.status()["codex"]["state"] == "ready"
    original = format_ops.prepare
    reservations = []
    def prepare(*args):
        prepared = original(*args)
        reservations.append(local_ai.act_engine())
        if flip_after_reserve:
            bridge.states = {'claude': 'ready', 'codex': 'ready'}
        return prepared
    monkeypatch.setattr(format_ops, 'prepare', prepare)
    post = make_thread_post(db, user, parts=['first typo', 'second typo'], social_connection_id=x.id)
    if surface == 'mcp':
        result = await tools_format.format_post(post_id=str(post.id), ai_source='codex_subscription')
        assert result['changed'] and result['credits_charged'] == 0
    else:
        _, key = api_keys.create_key(db, user, name='test', scopes=[])
        response = await _post(fastapi_app, f'/api/v1/posts/{post.id}/format', key, {'ai_source': 'codex_subscription'})
        assert response.status_code == 200, response.text
        assert response.json()['changed'] and response.json()['credits_charged'] == 0
    [row] = _rows(db, user)
    assert reservations == ['codex']
    assert row.model == 'codex-subscription' and row.credits == 0 and row.status == 'success'
    assert len(bridge.bodies('/generate')) == 2
    assert {body['provider'] for body in bridge.bodies('/generate')} == {'codex'}


async def test_rest_explicit_disabled_subscription_is_a_typed_refusal_before_reservation(fastapi_app, db, fake_redis):  # noqa: F811
    user = make_user(db)
    _, key = api_keys.create_key(db, user, name="off", scopes=[])
    response = await _post(fastapi_app, "/api/v1/format", key,
                           {"text": "A typo", "ai_source": "codex_subscription"})
    assert response.status_code == 422
    assert response.json()["code"] == "local_subscription_disabled"
    assert _rows(db, user) == []


async def test_active_bridge_does_not_redirect_unselected_rest_format(fastapi_app, db, fake_redis, model, monkeypatch, _no_unmocked_http):  # noqa: F811
    from tests.support.local_ai_bridge import turn_on
    user = make_user(db, agent_preferences={"local_subscriptions": {"claude": True, "codex": True}})
    make_credit_purchase(db, user, credits=int(CREDIT_COST_POST_ASSISTANT * 3))
    _, key = api_keys.create_key(db, user, name="api-default", scopes=[])
    bridge = turn_on(monkeypatch, _no_unmocked_http)
    model[1]["typo"] = "Fixed."
    response = await _post(fastapi_app, "/api/v1/format", key, {"text": "typo"})
    assert response.status_code == 200, response.text
    assert response.json()["credits_charged"] == float(CREDIT_COST_POST_ASSISTANT)
    [row] = _rows(db, user)
    assert row.credits == CREDIT_COST_POST_ASSISTANT and row.model != "codex-subscription"
    assert bridge.requests == []
