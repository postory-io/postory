"""Shared reliability primitives for Threads content fetches."""

import asyncio
import logging
from collections.abc import Iterable

import httpx

from app.services import refresh_progress

logger = logging.getLogger(__name__)

INSIGHT_METRICS = ("views", "likes", "replies", "reposts", "quotes", "shares")
INSIGHT_CONCURRENCY = 8
INSIGHT_MAX_ATTEMPTS = 3
_RETRY_DELAYS = (0.5, 1.5)


class ThreadsFetchItems(list[dict]):
    """A JSON-compatible list carrying transient fetch state for its caller.

    SQLAlchemy persists this exactly like a normal list. The attributes exist
    only while the refresh is running, which is where cache replacement and
    freshness decisions are made.
    """

    def __init__(
        self,
        values: Iterable[dict] = (),
        *,
        source_complete: bool = True,
        insights_complete: bool = True,
    ) -> None:
        super().__init__(values)
        self.source_complete = source_complete
        self.insights_complete = insights_complete


def _retryable(response: httpx.Response) -> bool:
    return response.status_code == 429 or response.status_code >= 500


async def fetch_media_insights(
    client: httpx.AsyncClient,
    *,
    api_base: str,
    access_token: str,
    media_ids: Iterable[str],
    kind: str,
) -> list[dict]:
    """Fetch per-media insights with bounded concurrency and transient retries."""

    semaphore = asyncio.Semaphore(INSIGHT_CONCURRENCY)
    ids = [str(media_id) for media_id in media_ids]
    # A tracked refresh shows these calls as they finish.
    refresh_progress.plan(kind, len(ids))

    async def fetch_one(media_id: str) -> dict:
        try:
            return await _fetch_one(media_id)
        finally:
            refresh_progress.advance(kind)

    async def _fetch_one(media_id: str) -> dict:
        async with semaphore:
            for attempt in range(INSIGHT_MAX_ATTEMPTS):
                response: httpx.Response | None = None
                try:
                    response = await client.get(
                        f"{api_base}/{media_id}/insights",
                        params={
                            "metric": ",".join(INSIGHT_METRICS),
                            "access_token": access_token,
                        },
                    )
                    if response.status_code == 200:
                        metrics: dict[str, object] = {}
                        for row in response.json().get("data", []):
                            values = row.get("values", [])
                            if values and row.get("name") in INSIGHT_METRICS:
                                metrics[row["name"]] = values[0].get("value", 0)
                        available = sorted(metrics)
                        return {
                            "id": media_id,
                            "insights_available": True,
                            "insights_complete": all(
                                metric in metrics for metric in INSIGHT_METRICS
                            ),
                            "views_available": "views" in metrics,
                            "insights_metrics_available": available,
                            **metrics,
                        }
                except (httpx.RequestError, ValueError, TypeError, AttributeError) as error:
                    logger.warning(
                        "Threads %s insights error for %s (attempt %d/%d): %r",
                        kind,
                        media_id,
                        attempt + 1,
                        INSIGHT_MAX_ATTEMPTS,
                        error,
                    )

                should_retry = response is None or _retryable(response)
                if not should_retry or attempt == INSIGHT_MAX_ATTEMPTS - 1:
                    if response is not None:
                        logger.warning(
                            "Threads %s insights returned %d for %s after %d attempt(s)",
                            kind,
                            response.status_code,
                            media_id,
                            attempt + 1,
                        )
                    break
                await asyncio.sleep(_RETRY_DELAYS[min(attempt, len(_RETRY_DELAYS) - 1)])

        return {
            "id": media_id,
            "insights_available": False,
            "insights_complete": False,
            "views_available": False,
            "insights_metrics_available": [],
        }

    return await asyncio.gather(*(fetch_one(media_id) for media_id in ids))
