"""Critical-review regressions: shared graph source, task overrides, delayed workers and stable schemas."""
import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from pydantic import TypeAdapter

from app.agents.action_settings import clear_action_settings, set_action_settings
from app.mcp import generation_media, generation_ops
from app.models.user import User
from app.services import assistant_credit, turn_credits
from app.services.llm import local_ai
from app.services.llm.local_ai_access import allowed_providers, permissions
from tests.factories import make_user
from tests.factories.credits import make_credit_purchase
from tests.support.local_ai_bridge import turn_on

IMAGE_ID = "codex-subscription-image"


async def test_shared_base_and_concurrent_action_overrides_do_not_cross_tasks(monkeypatch, _no_unmocked_http):
    turn_on(monkeypatch, _no_unmocked_http)
    with local_ai.turn():
        local_ai.rebind({'models': {'slug': 'codex-subscription'}})
        a_set, b_set = asyncio.Event(), asyncio.Event()
        async def action(slug, own, other):
            state = {'models': {'slug': 'codex-subscription'}}
            set_action_settings(state, model=slug)
            own.set()
            await other.wait()
            selected = local_ai.act_engine()
            with local_ai.source('api'):
                assert local_ai.act_engine() is None
            assert local_ai.act_engine() == selected
            clear_action_settings(state)
            assert local_ai.act_engine() == 'codex'
            return selected
        assert await asyncio.gather(action('sonnet', a_set, b_set),
                                    action('claude-subscription', b_set, a_set)) == [None, 'claude']
        assert local_ai.act_engine() == 'codex'


@pytest.mark.parametrize('enabled', [False, True])
def test_media_worker_uses_current_db_consent_and_ignores_broker_flags(monkeypatch, _no_unmocked_http, enabled):
    turn_on(monkeypatch, _no_unmocked_http)
    user_id, generation_id = uuid4(), uuid4()
    row = SimpleNamespace(id=generation_id, media=None, request={'model': 'codex-subscription'})
    current = SimpleNamespace(agent_preferences={'local_subscriptions': {'codex': enabled}})
    db = Mock()
    db.get.side_effect = lambda cls, key: current if cls is User else row
    monkeypatch.setattr(generation_ops, '_session', lambda: db)
    monkeypatch.setattr('app.services.post_generations.renew', lambda *args: datetime.now(timezone.utc))
    monkeypatch.setattr(generation_media, '_store_all', lambda *args: ([], []))
    seen = []
    def prepare(*args, **kwargs):
        assert allowed_providers() == (('codex',) if enabled else ())
        local_ai.validate_model('codex-subscription')
        seen.append('prepared')
        return object()
    async def start(*args):
        seen.append('started')
        return True
    async def refused(caller, row, token, exc, made, stored):
        assert allowed_providers() == ()
        assert exc.code == 'local_subscription_disabled'
        seen.append('refused')
    monkeypatch.setattr(generation_ops, '_prepare', prepare)
    monkeypatch.setattr(generation_ops, '_start', start)
    monkeypatch.setattr(generation_media, '_refused', refused)
    packed = {'user_id': str(user_id), 'is_admin': False, 'scopes': [], 'local_subscriptions': {'codex': not enabled}}
    with permissions({}):
        answer = generation_media.run(str(generation_id), datetime.now(timezone.utc).isoformat(), packed, [])
        assert allowed_providers() == ()
    assert answer == ('started' if enabled else 'refused')
    assert seen == (['prepared', 'started'] if enabled else ['refused'])
    db.get.assert_any_call(User, user_id)


def test_static_image_schema_accepts_known_subscription_but_off_invocation_is_typed(monkeypatch, _no_unmocked_http):
    from app.mcp import tools_images, image_ops, errors
    from app.services.images.models import API_IMAGE_MODELS
    turn_on(monkeypatch, _no_unmocked_http)
    assert set(TypeAdapter(tools_images.ImageModelId).json_schema()["enum"]) == set(API_IMAGE_MODELS)
    assert TypeAdapter(tools_images.ImageModelId).validate_python(IMAGE_ID) == IMAGE_ID
    with permissions({}):
        with pytest.raises(local_ai.SourceValidationError) as caught:
            image_ops._model_and_price({'prompt': 'A lime', 'model': IMAGE_ID})
        assert errors.error_body(caught.value)['code'] == 'local_subscription_disabled'
    with permissions({'local_subscriptions': {'codex': True}}):
        model, _, price = image_ops._model_and_price({'prompt': 'A lime', 'model': IMAGE_ID})
        assert model.id == IMAGE_ID and price == 0


def test_disabled_error_keeps_code_and_user_line_through_graph_and_mcp():
    from app.mcp.errors import error_body
    from app.services.agent_error import AgentError
    source = local_ai.SourceValidationError('Enable this subscription in Settings > General before using it.')
    try:
        raise RuntimeError('wrapped') from source
    except RuntimeError as wrapped:
        assert error_body(wrapped) == {'code': source.code, 'message': str(source)}
        agent = AgentError.from_exception(wrapped)
        assert agent.code == source.code and agent.user_message == str(source)
