"""Queued manual edits survive write/ack failures without losing newer edits."""

import pytest

from app.services import agent_queued_deltas
from app.services.adk_session import peek_pending_deltas, queue_state_delta
from tests.support.fakes.redis import fake_redis  # noqa: F401

pytestmark = pytest.mark.unit


async def test_failed_ack_reapplies_prefix_and_newer_edit_wins(fake_redis, monkeypatch):
    queue_state_delta("s", {"selected_post_id": "old"})
    writes = []

    async def write(_uid, _sid, delta, **_kwargs):
        writes.append(delta)
        if len(writes) == 1:
            queue_state_delta("s", {"selected_post_id": "new"})

    real_ack = agent_queued_deltas.ack_pending_deltas
    ack_calls = 0

    def flaky_ack(sid, count):
        nonlocal ack_calls
        ack_calls += 1
        if ack_calls == 1:
            assert peek_pending_deltas(sid) == [
                {"selected_post_id": "old"}, {"selected_post_id": "new"},
            ]
            raise RuntimeError("redis ack unavailable")
        real_ack(sid, count)

    monkeypatch.setattr(agent_queued_deltas, "ack_pending_deltas", flaky_ack)
    await agent_queued_deltas.flush_queued_deltas_inline("user", "s", write)

    assert writes == [
        {"selected_post_id": "old"}, {"selected_post_id": "new"},
    ]
    assert peek_pending_deltas("s") == []
