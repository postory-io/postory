"""LinkedIn Personal delete (``linkedin_delete.delete_from_linkedin``).

``DELETE /rest/posts/{url-encoded urn}`` with the versioned Rest.li headers;
204 is deleted (LinkedIn answers 204 for an already-deleted post too), 404/410
already gone, the rest a ``deletion.DeleteFailed`` code read from the status.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.models.social_connection import SocialConnection
from app.services.linkedin_connector import LINKEDIN_API_VERSION
from app.services.linkedin_delete import delete_from_linkedin
from app.services.networks import deletion
from app.services.networks.registry import get_provider
from tests.factories import make_linkedin_connection, make_user

URN = "urn:li:share:7123456789"
DELETE_URL = "https://api.linkedin.com/rest/posts/urn%3Ali%3Ashare%3A7123456789"


def _conn(db, **kw):
    kw.setdefault("token_expires_at", datetime.now(timezone.utc) + timedelta(days=30))
    return make_linkedin_connection(db, make_user(db), token_status="valid", **kw)


async def test_204_deletes_with_the_encoded_urn_and_restli_headers(db, mock_http):
    conn = _conn(db)
    route = mock_http.delete(DELETE_URL).mock(return_value=httpx.Response(204))

    assert await delete_from_linkedin(db, conn, URN) == deletion.DELETED

    headers = route.calls.last.request.headers
    assert headers["Authorization"] == "Bearer tok"
    assert headers["LinkedIn-Version"] == LINKEDIN_API_VERSION
    assert headers["X-Restli-Protocol-Version"] == "2.0.0"
    assert headers["X-RestLi-Method"] == "DELETE"


async def test_through_the_provider(db, mock_http):
    conn = _conn(db)
    mock_http.delete(DELETE_URL).mock(return_value=httpx.Response(204))
    provider = get_provider("linkedin")

    assert provider.capability_state(conn, "delete") == "available"
    assert await provider.delete_post(db, conn, URN, is_first=True) == deletion.DELETED


@pytest.mark.parametrize("status", [404, 410])
async def test_gone_is_already_gone(db, mock_http, status):
    conn = _conn(db)
    mock_http.delete(DELETE_URL).mock(return_value=httpx.Response(status))
    assert await delete_from_linkedin(db, conn, URN) == deletion.ALREADY_GONE


@pytest.mark.parametrize(
    "status, code",
    [(429, deletion.RATE_LIMITED), (403, deletion.FORBIDDEN), (500, deletion.PLATFORM_ERROR)],
)
async def test_failures_carry_a_code_from_the_status(db, mock_http, status, code):
    conn = _conn(db)
    mock_http.delete(DELETE_URL).mock(return_value=httpx.Response(status, text="LinkedIn prose"))
    with pytest.raises(deletion.DeleteFailed) as exc:
        await delete_from_linkedin(db, conn, URN)
    assert exc.value.code == code


async def test_401_marks_the_connection_expired(db, mock_http):
    conn = _conn(db)
    mock_http.delete(DELETE_URL).mock(return_value=httpx.Response(401))
    with pytest.raises(deletion.DeleteFailed) as exc:
        await delete_from_linkedin(db, conn, URN)
    assert exc.value.code == deletion.AUTH
    db.expire_all()
    assert db.get(SocialConnection, conn.id).token_status == "expired"


async def test_a_lapsed_token_refuses_without_a_call(db, mock_http):
    conn = _conn(db, token_expires_at=datetime.now(timezone.utc) - timedelta(minutes=1))
    with pytest.raises(deletion.DeleteFailed) as exc:
        await delete_from_linkedin(db, conn, URN)
    assert exc.value.code == deletion.AUTH
    assert mock_http.calls.call_count == 0


async def test_an_id_that_is_no_post_urn_is_never_sent(db, mock_http):
    conn = _conn(db)
    with pytest.raises(deletion.DeleteFailed) as exc:
        await delete_from_linkedin(db, conn, "../me")
    assert exc.value.code == deletion.PLATFORM_ERROR
    assert mock_http.calls.call_count == 0


def test_an_expired_account_must_reconnect_to_delete():
    from types import SimpleNamespace

    provider = get_provider("linkedin")
    assert provider.capability_state(SimpleNamespace(token_status="expired"), "delete") == "needs_reconnect"
