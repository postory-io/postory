"""Subscription accounting must not append behind a live DatabaseSessionService Runner."""
import asyncio
import json
from uuid import uuid4

import httpx
import pytest
from google.adk.agents import LlmAgent, ParallelAgent, SequentialAgent
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.adk.runners import Runner
from google.genai import types

from app.services import adk_session, turn_queue, turn_credits
from app.services.llm import local_ai
from tests.factories.adk_db_sessions import (
    adk_db_service, delete_adk_sessions, install_adk_db_service, make_db_adk_session,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.support.local_ai_bridge import URL, done, turn_on


class SubscriptionModel(BaseLlm):
    model: str = 'opaque-model'

    async def generate_content_async(self, llm_request, stream=False):
        async for response in local_ai.generate(llm_request, 'codex', 'writing', stream):
            yield response


@pytest.mark.usefixtures('fake_redis')
@pytest.mark.parametrize('mode', ['single', 'parallel', 'api'])
def test_a_real_runner_can_append_tool_and_final_events_after_subscription_answers(monkeypatch, _no_unmocked_http, mode):
    turn_on(monkeypatch, _no_unmocked_http)
    service = adk_db_service()
    install_adk_db_service(monkeypatch, service)
    user, task = str(uuid4()), str(uuid4())
    state = {'_turn': {'task_id': task}, 'models': {'slug': 'sonnet' if mode == 'api' else 'codex-subscription'}}
    sid = make_db_adk_session(service, user, state=state)
    turn_queue.enqueue(turn_queue.make_payload(task, sid, user, 'hi', 'codex-subscription'))
    from app.services.task_redis import get_redis
    get_redis().set(f'task:session:{sid}', task)
    assert turn_queue.claim_start(task, sid, 'worker') == 'claimed'
    calls = []
    def echo_fact(value: str) -> dict:
        """Return the provided fact."""
        calls.append(value)
        return {'value': value}
    def bridge_answer(request):
        body = json.loads(request.content)
        returned = any(p.get('type') == 'tool_result' for m in body.get('messages', []) for p in m.get('parts', []))
        line = done('Final answer' if returned else '', model='opaque-model',
                    tool_calls=[] if returned else [{'id': 'echo', 'name': 'echo_fact', 'args': {'value': 'a fact'}}])
        return httpx.Response(200, content=(json.dumps(line) + '\n').encode())
    _no_unmocked_http.post(URL + '/generate').mock(side_effect=bridge_answer)
    def agent(name):
        return LlmAgent(name=name, model=SubscriptionModel(), tools=[echo_fact], instruction='Answer.')
    async def api_reservation(callback_context, llm_request):
        hold = await turn_credits.reserve({}, chat=True)
        hold.settle({}, {})
    class ApiModel(BaseLlm):
        model: str = 'fake-api'
        async def generate_content_async(self, llm_request, stream=False):
            yield LlmResponse(content=types.Content(role='model', parts=[types.Part(text='Final answer')]))
    root = (SequentialAgent(name='root', sub_agents=[
        ParallelAgent(name='writers', sub_agents=[agent('left'), agent('right')]), agent('final')])
        if mode == 'parallel' else LlmAgent(name='api', model=ApiModel(), before_model_callback=api_reservation)
        if mode == 'api' else agent('single'))
    async def run():
        with local_ai.turn(), turn_credits.metered(user):
            await local_ai.bind_history(state, user, sid)
            runner = Runner(agent=root, app_name=adk_session.APP_NAME, session_service=service)
            events = [event async for event in runner.run_async(user_id=user, session_id=sid,
                      new_message=types.Content(role='user', parts=[types.Part(text='hi')]))]
            return events, local_ai.turn_usage()
    try:
        events, usage = asyncio.run(run())
        assert len(calls) == (3 if mode == 'parallel' else 0 if mode == 'api' else 1)
        assert mode == 'api' or any(p.function_response for e in events for p in (e.content.parts if e.content else []))
        assert any(p.text == 'Final answer' for e in events for p in (e.content.parts if e.content else []))
        assert usage['calls'] == ({} if mode == 'api' else {'opaque-model': 6 if mode == 'parallel' else 2})
        from app.services.turn_subscription import BILLING_KEY, history, read_checkpoint
        facts = read_checkpoint(task, user, sid)
        assert facts['calls'] == usage['calls']
        assert bool(facts.get('paid_chat')) == (mode == 'api')
        # The safe post-run merge can retain the final snapshot in ADK for Redis-loss recovery.
        asyncio.run(adk_session.update_session_state(user, sid, {BILLING_KEY: facts}, with_events=False))
        fresh = asyncio.run(service.get_session(app_name=adk_session.APP_NAME, user_id=user, session_id=sid))
        get_redis().expire(turn_queue.state_key(task), 0)
        assert history(fresh.state, user_id=user, session_id=sid) == facts
    finally:
        delete_adk_sessions([sid])
        asyncio.run(service.db_engine.dispose())


@pytest.mark.usefixtures('fake_redis')
def test_concurrent_answer_checkpoints_never_lose_calls(monkeypatch, _no_unmocked_http):
    turn_on(monkeypatch, _no_unmocked_http)
    service = adk_db_service()
    install_adk_db_service(monkeypatch, service)
    user, task = str(uuid4()), str(uuid4())
    state = {'_turn': {'task_id': task}, 'models': {'slug': 'codex-subscription'}}
    sid = make_db_adk_session(service, user, state=state)
    turn_queue.enqueue(turn_queue.make_payload(task, sid, user, 'hi', None))
    from app.services.task_redis import get_redis
    get_redis().set(f'task:session:{sid}', task)
    assert turn_queue.claim_start(task, sid, 'worker') == 'claimed'
    async def run():
        with local_ai.turn():
            await local_ai.bind_history(state, user, sid)
            async def answer(n):
                __import__("local_ai.runtime", fromlist=["_answered"])._answered('claude' if n % 2 else 'codex', 'opaque', 'test')
                await local_ai.persist_usage()
            await asyncio.gather(*(answer(n) for n in range(20)))
    try:
        asyncio.run(run())
        from app.services.turn_subscription import read_checkpoint
        facts = read_checkpoint(task, user, sid)
        assert facts['calls'] == {'opaque': 20}
        assert facts['call_providers'] == {'claude': {'opaque': 10}, 'codex': {'opaque': 10}}
    finally:
        delete_adk_sessions([sid])
        asyncio.run(service.db_engine.dispose())


@pytest.mark.usefixtures('fake_redis')
def test_safe_final_snapshot_keeps_live_paid_calls_after_task_hash_loss(monkeypatch, _no_unmocked_http):
    from app.config import settings
    from app.services.llm.local_ai_history import billing_delta, final_history
    from app.services.task_redis import get_redis
    from app.services.turn_subscription import BILLING_KEY, history

    turn_on(monkeypatch, _no_unmocked_http)
    service = adk_db_service()
    install_adk_db_service(monkeypatch, service)
    user, task = str(uuid4()), str(uuid4())
    state = {'_turn': {'task_id': task}, 'models': {'slug': 'sonnet'}}
    sid = make_db_adk_session(service, user, state=state)
    turn_queue.enqueue(turn_queue.make_payload(task, sid, user, 'hi', 'sonnet'))
    r = get_redis()
    r.set(f'task:session:{sid}', task)
    assert turn_queue.claim_start(task, sid, 'worker') == 'claimed'
    async def finish():
        with local_ai.turn():
            await local_ai.bind_history(state, user, sid)
            __import__("local_ai.runtime", fromlist=["_answered"])._answered('codex', 'opaque', 'test')
            local_ai.note_paid_chat(True)
            await local_ai.persist_usage()
            r.expire(turn_queue.state_key(task), 0)
            monkeypatch.setattr(settings, 'local_ai_bridge_url', '')
            facts = billing_delta(state, user, sid)[BILLING_KEY]
            assert billing_delta(state, 'foreign-user', sid) == {}
            assert facts['paid_chat'] and facts['calls'] == {'opaque': 1}
            assert 'calls' not in final_history({'_turn': {'task_id': 'other'}}, user, sid)
            await adk_session.update_session_state(user, sid, {BILLING_KEY: facts}, with_events=False)
    try:
        asyncio.run(finish())
        monkeypatch.setattr(settings, 'local_ai_bridge_url', '')
        fresh = asyncio.run(service.get_session(app_name=adk_session.APP_NAME, user_id=user, session_id=sid))
        facts = history(fresh.state, user_id=user, session_id=sid)
        assert facts['model_slug'] == 'sonnet' and facts['paid_chat']
        assert facts['calls'] == {'opaque': 1} and facts['call_providers'] == {'codex': {'opaque': 1}}
        assert r.exists(turn_queue.state_key(task)) == 0
    finally:
        delete_adk_sessions([sid])
        asyncio.run(service.db_engine.dispose())


@pytest.mark.usefixtures('fake_redis')
def test_unselected_new_chat_with_opt_in_retains_paid_api_message_provenance(monkeypatch, _no_unmocked_http):
    turn_on(monkeypatch, _no_unmocked_http)
    service = adk_db_service()
    install_adk_db_service(monkeypatch, service)
    user, task = str(uuid4()), str(uuid4())
    state = {'_turn': {'task_id': task}, 'models': None}
    sid = make_db_adk_session(service, user, state=state)
    turn_queue.enqueue(turn_queue.make_payload(task, sid, user, 'hi', None))
    from app.services.task_redis import get_redis
    get_redis().set(f'task:session:{sid}', task)
    assert turn_queue.claim_start(task, sid, 'worker') == 'claimed'
    async def prove():
        with local_ai.turn():
            await local_ai.bind_history(state, user, sid)
            assert local_ai.message_provider() is None
            assert await local_ai.engine_for_call() is None
            from app.services.llm.local_ai_history import final_history
            assert final_history(state, user, sid)['chat_provider'] is None
    try:
        asyncio.run(prove())
    finally:
        delete_adk_sessions([sid])
        asyncio.run(service.db_engine.dispose())
