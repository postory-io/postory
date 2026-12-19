"""Celery task: the background OAuth-token and profile sweep.

This is the safety net for inactive users — the one that refreshes a Threads
token before it lapses even though its owner hasn't opened the app in a month.
The lazy per-call-site refresh covers everyone else.

It used to run as `token_refresh_loop`, an asyncio task on the `back` lifespan.
Two things were wrong with that. The sweep's 24-hour timer restarted on every
deploy, so it fired at boot and then usually never again. And it made the API
container single-instance by construction: raising uvicorn to `--workers 4`
would have started four concurrent sweeps racing each other over X/Threads
single-use refresh tokens, where the loser persists a token the platform has
already rotated away — i.e. it revokes live user connections.

On Beat there is exactly one scheduler, so both problems go away and the API is
free to run multiple workers.
"""

import logging

from celery import shared_task

from app.services.llm.litellm_clients import run_closing

logger = logging.getLogger(__name__)


@shared_task(name="app.tasks.token_refresh.sweep_tokens_and_profiles", ignore_result=True)
def sweep_tokens_and_profiles() -> None:
    """One pass of the token sweep, then the (Redis-debounced) profile sweep."""
    # Lazy import: profile_refresh pulls in x_connector, which is heavy.
    from app.services.profile_refresh import refresh_all_profiles
    from app.services.token_refresh import (
        _claim_profile_sweep,
        _release_profile_sweep,
        PROFILE_SWEEP_DEBOUNCE_HOURS,
        refresh_expiring_tokens,
    )

    async def _run() -> None:
        try:
            await refresh_expiring_tokens()
        except Exception:
            logger.exception("Unhandled error in refresh_expiring_tokens")

        if not _claim_profile_sweep():
            logger.info(
                "Profile sweep skipped — one already ran within the last %dh",
                PROFILE_SWEEP_DEBOUNCE_HOURS,
            )
            return
        try:
            if not await refresh_all_profiles():
                _release_profile_sweep()
        except Exception:
            logger.exception("Unhandled error in refresh_all_profiles")
            _release_profile_sweep()

    run_closing(_run())
