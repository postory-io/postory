"""Billing snapshots share the existing task hash's identity, ordering and lifetime."""
import json

import pytest

from app.services import turn_queue as q
from app.services.turn_subscription import BILLING_KEY, checkpoint, history, read_checkpoint
from tests.support.fakes.redis import fake_redis  # noqa: F401


@pytest.mark.usefixtures('fake_redis')
def test_checkpoint_cas_never_recreates_hashes_or_changes_queue_ttl():
    from app.services.task_redis import get_redis
    r = get_redis()
    facts = {'task_id': 't', 'sequence': 1, 'model_slug': 'codex-subscription',
             'chat_provider': 'codex', 'calls': {'opaque': 1}}
    assert checkpoint(facts, 'u', 's') is False
    assert r.exists(q.state_key('t')) == 0
    q.enqueue(q.make_payload('t', 's', 'u', 'hi', None))
    assert checkpoint(facts, 'u', 's') is False
    r.set('task:session:s', 't')
    assert q.claim_start('t', 's', 'worker') == 'claimed'
    assert checkpoint(facts, 'other', 's') is False
    assert checkpoint(facts, 'u', 'other') is False
    assert checkpoint(facts, 'u', 's') is True
    assert r.ttl(q.state_key('t')) == -1
    latest = {**facts, 'sequence': 3, 'calls': {'opaque': 3}}
    assert checkpoint(latest, 'u', 's') is True
    assert checkpoint({**facts, 'sequence': 2}, 'u', 's') is False
    assert checkpoint({**latest, 'calls': {'opaque': 99}}, 'u', 's') is False
    assert read_checkpoint('t', 'u', 's') == latest
    assert read_checkpoint('t', 'other', 's') is None
    assert q.finish('t', q.FAILED)
    assert r.ttl(q.state_key('t')) == q.TERMINAL_TTL
    assert not checkpoint({**latest, 'sequence': 4}, 'u', 's')
    assert read_checkpoint('t', 'u', 's') == latest
    assert 0 < r.ttl(q.state_key('t')) <= q.TERMINAL_TTL
    r.expire(q.state_key('t'), 0)
    assert not checkpoint({**latest, 'sequence': 5}, 'u', 's')
    assert r.exists(q.state_key('t')) == 0


@pytest.mark.usefixtures('fake_redis')
def test_history_prefers_matching_checkpoint_then_adk_then_legacy_without_mode():
    from app.services.task_redis import get_redis
    state = {'_turn': {'task_id': 't'}, 'models': {'slug': 'sonnet'},
             BILLING_KEY: {'task_id': 't', 'model_slug': 'codex-subscription', 'chat_provider': 'codex'}}
    q.enqueue(q.make_payload('t', 's', 'u', 'hi', None))
    get_redis().set('task:session:s', 't')
    assert q.claim_start('t', 's', 'worker') == 'claimed'
    saved = {'task_id': 't', 'sequence': 1, 'paid_chat': True, 'calls': {'opaque': 2}}
    assert checkpoint(saved, 'u', 's')
    assert history(state, user_id='u', session_id='s') == saved
    assert history(state, user_id='other', session_id='s') == state[BILLING_KEY]
    get_redis().hset(q.state_key('t'), 'billing', json.dumps({**saved, 'task_id': 'different'}))
    assert history(state, user_id='u', session_id='s') == state[BILLING_KEY]
    state['_turn'] = {'task_id': 'new'}
    assert history(state, user_id='u', session_id='s') == {'task_id': 'new', 'model_slug': 'sonnet', 'chat_provider': None}
