"""The worker half of a ``generate_post`` request with files.

``fetch_and_start`` stores the request's files and starts its turn (``mcp/generation_media.run``). It takes
its claim once, so a duplicate delivery does nothing; one a dead worker left is ended by the 15 s sweep
(``agent_orphan_sweep``).
"""

from __future__ import annotations

from contextvars import copy_context

from celery import shared_task

#: ``mcp.generation_media.FETCH_BUDGET_S`` and the start of the turn; under
#: ``post_generations.MEDIA_GRACE_S`` with the queue's wait apart (the job renews the claim as it starts).
SOFT_TIME_LIMIT_S = 200
TIME_LIMIT_S = 240


@shared_task(name="app.tasks.generation_media.fetch_and_start", ignore_result=True,
             soft_time_limit=SOFT_TIME_LIMIT_S, time_limit=TIME_LIMIT_S)
def fetch_and_start(generation_id: str, token: str, caller: dict, items: list) -> str:
    from app.mcp import generation_media

    # The caller's commerce policy is a context variable: it ends with this job.
    return copy_context().run(generation_media.run, generation_id, token, caller, items)
