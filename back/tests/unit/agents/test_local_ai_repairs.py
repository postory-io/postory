"""Approved subscription repair regressions: historical facts, routing and reply persistence."""
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.plans import SUBSCRIPTION_PART, turn_total
from app.services import turn_credits as tc, turn_recovery
from app.services.llm import local_ai
from tests.support.local_ai_bridge import turn_on

IMAGE_ID = "codex-subscription-image"


@pytest.fixture
def bridge(monkeypatch, _no_unmocked_http):
    fake = turn_on(monkeypatch, _no_unmocked_http)
    with local_ai.turn():
        local_ai.rebind({"models": {"slug": "claude-subscription"}})
        yield fake


def test_lost_photos_keep_their_historical_subscription_when_mode_is_off(monkeypatch):
    monkeypatch.setattr(local_ai, 'enabled', lambda: False)
    monkeypatch.setattr(local_ai, 'provider', lambda: None)
    acts = {'photo:1': {'part': 'photos', 'sub': 'codex'}, 'photo:2': {'part': 'photos'}}
    state = {'_photos_read': {'turn': 't'}, '_turn_charges': acts, 'models': {'slug': 'codex-subscription'}}
    monkeypatch.setattr(turn_recovery, 'read_state_value', lambda u, s, k: state.get(k))
    photos, parts = turn_recovery.lost_turn_parts('u', 's', 't', 'codex-subscription')
    assert photos == 2
    assert parts[SUBSCRIPTION_PART]['photos'] == 1
    assert parts[SUBSCRIPTION_PART]['chat'] == 1
    assert turn_total(parts) == turn_total({'photos': 1}) - turn_total()


def test_calls_survive_an_api_turn_after_the_temporary_subscription_is_restored(bridge):
    with local_ai.turn(), tc.metered('u'):
        local_ai.rebind({'models': {'slug': 'sonnet'}})
        local_ai.rebind({'models': {'slug': 'claude-subscription'}})
        __import__("local_ai.runtime", fromlist=["_answered"])._answered('claude', 'opaque-model-id', 'test')
        local_ai.rebind({'models': {'slug': 'sonnet'}})
        parts = tc.bill_parts({})
    assert parts[SUBSCRIPTION_PART]['calls'] == {'opaque-model-id': 1}
    assert parts[SUBSCRIPTION_PART]['provider'] == 'claude'
    assert turn_total(parts) == turn_total()


def test_calls_without_a_final_provider_are_never_discarded():
    assert tc.parts_of({}, calls={'opaque': 1})[SUBSCRIPTION_PART]['calls'] == {'opaque': 1}


async def test_cold_reservation_binds_the_ready_provider_for_its_call(bridge):
    bridge.states = {'claude': 'logged_out', 'codex': 'ready'}
    with local_ai.turn():
        local_ai.rebind({'models': {'slug': 'codex-subscription'}})
        assert await local_ai.resolve_engine() == 'codex'
        assert tc.on_subscription({'p': {'part': 'posts'}})['p']['sub'] == 'codex'
        bridge.states = {'claude': 'ready', 'codex': 'logged_out'}
        assert await local_ai.resolve_engine() == 'codex'
        local_ai.rebind({'models': {'slug': 'sonnet'}})
        assert await local_ai.engine_for_call() is None


def test_writer_deadlines_match_actual_provider(bridge, monkeypatch):
    from app.agents.graph.pipeline import writers
    monkeypatch.setattr(writers, 'get_model_for_agent', lambda *a, **k: 'model')
    monkeypatch.setattr(writers, 'Agent', lambda **kw: SimpleNamespace(**kw))
    assert writers.create_graph_writer('claude-subscription').timeout == 270
    assert writers.create_graph_writer('sonnet').timeout == 120


async def test_search_sends_the_bridge_deadline_and_keeps_http_margin(bridge, _no_unmocked_http):
    import local_ai.bridge as adapter
    seen = []
    route = _no_unmocked_http.post('http://bridge.test/search')
    handler = bridge._handle
    def reply(request):
        seen.append(request.extensions['timeout']['read'])
        return handler(request)
    route.mock(side_effect=reply)
    await adapter.search('codex', 'q')
    assert bridge.bodies('/search')[0]['timeout'] == 180
    assert seen == [200]
    assert adapter.STATUS_TIMEOUT.read == 20


@pytest.mark.parametrize('providers', [('codex', 'codex'), ('codex', None), (None, None)])
def test_plural_rescued_images_word_the_free_and_paid_routes(providers):
    from app.agents.graph.pipeline.image_draw import rescue_lines
    cards = [{'model': IMAGE_ID if p else 'paid', 'generation': {'status': 'running'}} for p in providers]
    text = ' '.join(rescue_lines(cards))
    if all(providers):
        assert 'on your subscription' in text and 'charged' not in text
    elif any(providers):
        assert 'on your subscription' in text and 'charged' in text
    else:
        assert 'charged when they land' in text


def test_free_carousel_ignores_negative_balance_but_keeps_hourly_gate(monkeypatch):
    from app.agents.graph.pipeline import carousel_draw
    from app.services import plan_limits, publish_credits
    from app.services.images import jobs
    from app import database
    user = SimpleNamespace(id=uuid4(), plan='starter')
    db = SimpleNamespace(get=lambda *a: user, close=lambda: None)
    monkeypatch.setattr(database, 'SessionLocal', lambda: db)
    monkeypatch.setattr(plan_limits, 'enforcement_active', lambda u: True)
    monkeypatch.setattr(publish_credits, 'publish_credits_available', lambda *a: -5)
    monkeypatch.setattr(jobs, 'hourly_wait', lambda *a: None)
    assert carousel_draw._room(str(user.id), 0, 3)[0] is None
    assert carousel_draw._room(str(user.id), 1, 3)[0] == 'credit_limit'
    monkeypatch.setattr(jobs, 'hourly_wait', lambda *a: 20)
    assert carousel_draw._room(str(user.id), 0, 3)[:2] == ('rate_limited', 20)


def test_reloaded_image_closing_keeps_structured_subscription_failure():
    from app.agents.graph.pipeline.image_draw import closing_message
    # Saved before sign-in moved into the app: its old `login_command` is not read.
    failure = {'provider': 'codex', 'code': 'logged_out', 'login_command': 'codex login', 'resets_at': None}
    closing = {'reason': 'failed', 'failure': 'subscription_logged_out', 'subscription_failure': failure,
               'counts': {'posts_kept': 1}}
    text = closing_message(closing, [{'generation': {'status': 'running'}, 'model': IMAGE_ID}])
    assert 'Your Codex subscription isn\'t logged in.' in text
    assert 'in the model menu' in text and 'codex login' not in text and 'Please try again.' not in text
