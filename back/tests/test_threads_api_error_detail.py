"""Threads API failures must be diagnosable in logs and actionable for the user.

Reproduces the two real prod responses behind the "Failed to create Threads
post" incident: a generic ``code: 1`` envelope and an entirely
empty body, which used to log as `Threads container creation failed: ` — no
status code, no reason.
"""

import logging

import httpx
import pytest
from fastapi import HTTPException

from app.services.connectors import (
    _raise_threads_api_error,
    _raise_threads_write_error,
)


def _response(status_code: int, *, text: str = "", headers: dict | None = None):
    return httpx.Response(
        status_code=status_code,
        text=text,
        headers=headers or {},
        request=httpx.Request("POST", "https://graph.threads.net/v1.0/1/threads"),
    )


# The generic envelope Meta returns for BOTH a Threads outage and an account it
# has barred from publishing — HTTP 500, code 2, is_transient true.
_GENERIC = (
    '{"error":{"message":"An unexpected error has occurred. Please retry your '
    'request later.","type":"OAuthException","is_transient":true,"code":2}}'
)


class _StubClient:
    """Stands in for the httpx client, answering only the quota probe."""

    def __init__(self, probe: httpx.Response):
        self._probe = probe

    async def get(self, *args, **kwargs):
        return self._probe


def _quota(used: int, total: int) -> httpx.Response:
    return _response(
        200,
        text=(
            '{"data":[{"quota_usage":%d,"config":{"quota_total":%d,'
            '"quota_duration":86400}}]}' % (used, total)
        ),
    )


async def _raise(probe: httpx.Response):
    await _raise_threads_write_error(
        _StubClient(probe),
        _response(500, text=_GENERIC),
        "Failed to create Threads media post",
        threads_user_id="1",
        access_token="tok",
        handle="janet.roe",
    )


def test_meta_message_reaches_the_user(caplog):
    resp = _response(400, text='{"error":{"code":1,"message":"An unknown error occurred"}}')

    with caplog.at_level(logging.ERROR), pytest.raises(HTTPException) as exc:
        _raise_threads_api_error(resp, "Failed to create Threads post")

    assert exc.value.status_code == 502
    assert exc.value.detail == "Failed to create Threads post: An unknown error occurred"
    assert "status=400" in caplog.text


def test_empty_body_still_logs_status_and_throttle_counters(caplog):
    resp = _response(429, headers={"x-app-usage": '{"call_count":100}'})

    with caplog.at_level(logging.ERROR), pytest.raises(HTTPException) as exc:
        _raise_threads_api_error(resp, "Failed to create Threads post")

    assert exc.value.detail == "Failed to create Threads post"
    assert "status=429" in caplog.text
    assert "<empty body>" in caplog.text
    assert "call_count" in caplog.text


def test_expired_token_still_routes_to_reconnect():
    resp = _response(401, text='{"error":{"code":190,"message":"Session expired"}}')

    with pytest.raises(HTTPException) as exc:
        _raise_threads_api_error(resp, "Failed to create Threads post")

    assert exc.value.status_code == 401
    assert "reconnect" in exc.value.detail.lower()


async def test_generic_error_with_reads_working_retries_and_names_the_account(caplog):
    """The 2026-08-06 incident: one account's writes failed for days with Meta's
    "please retry later" while two other accounts published fine — so a lasting
    block must end naming the account and coded ``account_restricted``. Prod
    2026-12-09: the same envelope with the probe at 200 was a one-off; the post
    published 57 s later. So it stays retryable (5xx) and carries the code the
    publisher records once its retries run out (``exhausted_code``)."""
    from app.services import publish_failure_codes as codes

    with caplog.at_level(logging.INFO), pytest.raises(HTTPException) as exc:
        await _raise(_quota(0, 250))

    assert exc.value.status_code == 502  # 5xx => the publisher retries with backoff
    assert codes.exhausted_code(exc.value) == codes.ACCOUNT_RESTRICTED
    assert "@janet.roe" in exc.value.detail
    # Reconnecting does not lift it, and a blip needs none.
    assert "reconnect" not in exc.value.detail.lower()
    assert "retry your request later" not in exc.value.detail
    assert "account-scoped" in caplog.text
    # No ERROR from the connector: a blip the retry clears must not page.
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


async def test_generic_error_with_reads_also_down_stays_retryable(caplog):
    """A real Threads blip breaks the read too — keep the 502 so the publisher
    retries with backoff, logged at INFO: the publisher's exhausted ERROR is
    the alarm (the first attempt paged P1)."""
    with caplog.at_level(logging.INFO), pytest.raises(HTTPException) as exc:
        await _raise(_response(500, text=_GENERIC))

    assert exc.value.status_code == 502
    assert "temporary" in exc.value.detail.lower()
    assert "status=500" in caplog.text
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


async def test_generic_error_with_quota_exhausted_names_the_daily_limit():
    with pytest.raises(HTTPException) as exc:
        await _raise(_quota(250, 250))

    assert exc.value.status_code == 400
    assert "250/250" in exc.value.detail


async def test_non_generic_errors_are_untouched_by_the_probe():
    """Code 190 must still reconnect even on the write path — the probe only
    ever runs for Meta's catch-all code 2."""
    with pytest.raises(HTTPException) as exc:
        await _raise_threads_write_error(
            _StubClient(_quota(0, 250)),
            _response(401, text='{"error":{"code":190,"message":"Session expired"}}'),
            "Failed to create Threads post",
            threads_user_id="1",
            access_token="tok",
        )

    assert exc.value.status_code == 401
