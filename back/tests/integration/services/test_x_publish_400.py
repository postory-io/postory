"""An X 400 on POST /2/tweets is terminal, like its 403.

A ``reply_settings`` the account may not use (``subscribers`` without a
subscription) comes back as a 400. It was a 502, which the publisher retries as
transient: two more attempts with the same body, media re-uploaded each time.
"""

from __future__ import annotations

import httpx
import pytest
from fastapi import HTTPException

from tests.factories import make_x_connection

pytestmark = pytest.mark.integration

X_TWEETS = "https://api.x.com/2/tweets"


async def test_x_400_is_a_terminal_client_error_with_x_s_own_words(client, db, user, mock_http):
    from app.services.x_connector import publish_to_x

    conn = make_x_connection(db, user)
    before = conn.token_status
    mock_http.post(X_TWEETS).mock(
        return_value=httpx.Response(
            400,
            json={
                "errors": [{"message": "reply_settings subscribers is not allowed for this account"}],
                "title": "Invalid Request",
                "detail": "One or more parameters to your request was invalid.",
                "type": "https://api.twitter.com/2/problems/invalid-request",
            },
        )
    )

    with pytest.raises(HTTPException) as ei:
        await publish_to_x(db, user.id, "hi", conn.id, reply_settings="subscribers")

    assert ei.value.status_code == 400
    assert getattr(ei.value, "failure_code", None) is None
    assert ei.value.detail == "X rejected the post: reply_settings subscribers is not allowed for this account"
    db.refresh(conn)
    assert conn.token_status == before


async def test_x_400_without_errors_falls_back_to_detail(client, db, user, mock_http):
    from app.services.x_connector import publish_to_x

    conn = make_x_connection(db, user)
    mock_http.post(X_TWEETS).mock(
        return_value=httpx.Response(400, json={"title": "Invalid Request", "detail": "Bad parameter."})
    )

    with pytest.raises(HTTPException) as ei:
        await publish_to_x(db, user.id, "hi", conn.id)

    assert ei.value.status_code == 400
    assert ei.value.detail == "X rejected the post: Bad parameter."


async def test_x_500_stays_a_retried_502(client, db, user, mock_http):
    from app.services.x_connector import publish_to_x

    conn = make_x_connection(db, user)
    mock_http.post(X_TWEETS).mock(return_value=httpx.Response(500, text="oops"))

    with pytest.raises(HTTPException) as ei:
        await publish_to_x(db, user.id, "hi", conn.id)

    assert ei.value.status_code == 502
