"""Threads content-fetch completeness and insight reliability."""

import asyncio

import httpx
import pytest

from app.services import connectors
from app.services.threads_fetch import (
    INSIGHT_CONCURRENCY,
    fetch_media_insights,
)
from tests.support.fakes.http import mock_threads_graph


def _insights(views: int = 0) -> dict:
    return {
        "data": [
            {"name": "views", "values": [{"value": views}]},
            {"name": "likes", "values": [{"value": 2}]},
            {"name": "replies", "values": [{"value": 1}]},
            {"name": "reposts", "values": [{"value": 0}]},
            {"name": "quotes", "values": [{"value": 0}]},
            {"name": "shares", "values": [{"value": 0}]},
        ]
    }


async def test_successful_zero_views_are_distinct_from_missing_insights(mock_http):
    mock_threads_graph(
        mock_http,
        "/v1.0/me/threads",
        {
            "data": [
                {
                    "id": "p1",
                    "timestamp": "2026-07-20T10:00:00Z",
                    "text": "hello",
                }
            ]
        },
    )
    mock_threads_graph(mock_http, "/v1.0/p1/insights", _insights(0))

    posts = await connectors.fetch_threads_posts_and_insights("token")

    assert posts.source_complete is True
    assert posts.insights_complete is True
    assert posts[0]["views"] == 0
    assert posts[0]["views_available"] is True


async def test_repost_facade_is_not_asked_for_insights(mock_http):
    mock_threads_graph(
        mock_http,
        "/v1.0/me/threads",
        {
            "data": [
                {"id": "p1", "timestamp": "2026-07-20T10:00:00Z", "text": "hi"},
                {
                    "id": "r1",
                    "media_type": "REPOST_FACADE",
                    "timestamp": "2026-07-20T11:00:00Z",
                },
            ]
        },
    )
    mock_threads_graph(mock_http, "/v1.0/p1/insights", _insights(3))
    # no /r1/insights mock: asking for it would fail the sync as incomplete

    posts = await connectors.fetch_threads_posts_and_insights("token")

    assert posts.insights_complete is True
    assert {p["id"] for p in posts} == {"p1", "r1"}


async def test_http_200_without_requested_views_is_incomplete(mock_http):
    mock_threads_graph(
        mock_http,
        "/v1.0/me/threads",
        {
            "data": [
                {
                    "id": "p1",
                    "timestamp": "2026-07-20T10:00:00Z",
                    "text": "hello",
                }
            ]
        },
    )
    mock_threads_graph(
        mock_http,
        "/v1.0/p1/insights",
        {"data": [{"name": "likes", "values": [{"value": 2}]}]},
    )

    posts = await connectors.fetch_threads_posts_and_insights("token")

    assert posts.insights_complete is False
    assert posts[0]["insights_available"] is True
    assert posts[0]["views_available"] is False


async def test_failed_first_post_page_is_not_a_successful_empty_feed(mock_http):
    mock_threads_graph(
        mock_http,
        "/v1.0/me/threads",
        {"error": {"message": "busy"}},
        status_code=503,
    )

    posts = await connectors.fetch_threads_posts_and_insights("token")

    assert posts == []
    assert posts.source_complete is False


async def test_followers_oauth_rejection_is_not_downgraded_to_missing_data(mock_http):
    mock_threads_graph(
        mock_http,
        "/v1.0/user-1/threads_insights",
        {"error": {"message": "expired", "code": 190}},
        status_code=400,
    )

    with pytest.raises(connectors.ThreadsTokenExpired):
        await connectors.fetch_threads_followers_count("bad-token", "user-1")


async def test_transient_insight_failure_is_retried(mock_http, monkeypatch):
    mock_threads_graph(
        mock_http,
        "/v1.0/me/threads",
        {
            "data": [
                {
                    "id": "p1",
                    "timestamp": "2026-07-20T10:00:00Z",
                    "text": "hello",
                }
            ]
        },
    )
    route = mock_threads_graph(mock_http, "/v1.0/p1/insights", _insights(10))
    route.mock(
        side_effect=[
            httpx.Response(503, json={"error": {"message": "busy"}}),
            httpx.Response(200, json=_insights(10)),
        ]
    )

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr("app.services.threads_fetch.asyncio.sleep", no_sleep)
    posts = await connectors.fetch_threads_posts_and_insights("token")

    assert route.call_count == 2
    assert posts[0]["views"] == 10
    assert posts[0]["views_available"] is True


async def test_failed_reply_page_is_marked_incomplete(mock_http, monkeypatch):
    route = mock_threads_graph(
        mock_http,
        "/v1.0/me/replies",
        {"error": {"message": "busy"}},
        status_code=503,
    )

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr("app.services.connectors.threads_fetch.asyncio.sleep", no_sleep)
    replies, permission = await connectors.fetch_threads_replies("token")

    assert route.call_count == 3
    assert replies == []
    assert replies.source_complete is False
    assert permission is None


@pytest.mark.parametrize(
    ("error", "calls", "permission"),
    [
        ({"code": 10, "message": "Application does not have permission"}, 1, False),
        ({"code": 200, "message": "Permissions error"}, 1, False),
        ({"code": 299, "message": "x"}, 1, False),
        # Message only, no code: never read the words — retried.
        ({"message": "Application does not have permission for this action"}, 3, None),
    ],
)
async def test_reply_permission_is_decided_by_meta_code(
    mock_http, monkeypatch, error, calls, permission
):
    route = mock_threads_graph(
        mock_http, "/v1.0/me/replies", {"error": error}, status_code=400
    )

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr("app.services.connectors.threads_fetch.asyncio.sleep", no_sleep)
    replies, got = await connectors.fetch_threads_replies("token")

    assert route.call_count == calls
    assert got is permission


async def test_reply_fetch_keeps_insights_for_normal_refreshes(mock_http):
    mock_threads_graph(
        mock_http,
        "/v1.0/me/replies",
        {
            "data": [
                {
                    "id": "r1",
                    "text": "A useful reply",
                    "timestamp": "2026-07-20T10:00:00Z",
                    "is_reply": True,
                    "replied_to": {"id": "p1", "username": "other"},
                }
            ]
        },
    )
    insights = mock_threads_graph(
        mock_http,
        "/v1.0/r1/insights",
        _insights(42),
    )

    replies, permission = await connectors.fetch_threads_replies("token")

    assert insights.call_count == 1
    assert permission is True
    assert replies.insights_complete is True
    assert replies[0]["views"] == 42
    assert replies[0]["views_available"] is True


async def test_insight_concurrency_is_bounded():
    class Client:
        active = 0
        peak = 0

        async def get(self, *_args, **_kwargs):
            self.active += 1
            self.peak = max(self.peak, self.active)
            await asyncio.sleep(0.01)
            self.active -= 1
            return httpx.Response(200, json=_insights(1))

    client = Client()
    rows = await fetch_media_insights(
        client,
        api_base="https://graph.threads.net/v1.0",
        access_token="token",
        media_ids=(f"p{i}" for i in range(25)),
        kind="post",
    )

    assert len(rows) == 25
    assert 1 < client.peak <= INSIGHT_CONCURRENCY


async def test_insight_calls_report_into_a_tracked_refresh():
    """A tracked refresh shows these calls as progress; a failed call still counts as done."""
    from app.services import refresh_progress

    class Client:
        async def get(self, url, **_kwargs):
            await asyncio.sleep(0)
            status = 400 if "/p3/" in url else 200  # non-retryable: one call
            return httpx.Response(status, json=_insights(1))

    with refresh_progress.track() as progress:
        rows = await fetch_media_insights(
            Client(),
            api_base="https://graph.threads.net/v1.0",
            access_token="token",
            media_ids=(f"p{i}" for i in range(5)),
            kind="reply",
        )

    assert len(rows) == 5
    assert progress.planned == {"reply": 5}
    assert progress.done == {"reply": 5}
