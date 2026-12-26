"""``generate_image``'s refusals after a quote (fix): the hourly
limit answers ``rate_limited`` with ``retry_after`` on MCP and REST, and no
refusal at the start burns the token the user approved; the call log keeps a
confirmation token's length only. ``call_provider`` and the worker task are
patched (``test_mcp_generate_image``'s fixtures)."""

from __future__ import annotations

import uuid
from decimal import Decimal

import httpx
import pytest
from fastmcp.exceptions import ToolError
from fastapi import HTTPException

from app.mcp import confirm_store, errors, tools_images
from app.models.image_generation import ImageGeneration
from app.models.mcp_oauth import McpCallLog
from app.services import api_keys
from app.services.images import jobs
from tests.factories import make_credit_purchase, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import error, store  # noqa: F401  (fixture imports)
from tests.unit.mcp.test_mcp_generate_image import provider, writer  # noqa: F401  (fixture imports)

pytestmark = pytest.mark.db


def _fill_the_hour(db, user) -> None:
    """``HOURLY_LIMIT`` starts in the last hour (failed ones count: a start is a start)."""
    for _ in range(jobs.HOURLY_LIMIT):
        db.add(ImageGeneration(
            user_id=user.id, prompt="p", model="google/gemini-nano-banana-3", aspect="1:1",
            status="failed", error_code="provider_error", price_credits=Decimal("7"),
            idempotency_key=uuid.uuid4(),
        ))
    db.commit()


def _state(token: str):
    record = confirm_store.peek(token)
    return record and record.get("state")


async def test_the_hourly_limit_is_rate_limited_and_keeps_the_token(db, writer, provider):
    user, _connection = writer
    quote = await tools_images.generate_image(prompt="a lime")
    token = quote["confirmation_token"]
    _fill_the_hour(db, user)

    with pytest.raises(ToolError) as raised:
        await tools_images.generate_image(confirmation_token=token)

    body = error(raised)
    assert body["code"] == "rate_limited" and 1 <= body["retry_after"] <= 3600
    assert "reconnect" not in body["message"].lower()
    assert _state(token) == "approved"  # not burned: usable once the hour frees
    assert provider["enqueued"] == []


async def test_a_quote_past_the_hourly_limit_is_refused_and_mints_nothing(db, writer, provider, monkeypatch):
    """Two takes with one start left: refused at the price, not after the user's yes."""
    user, _connection = writer
    _fill_the_hour(db, user)
    db.delete(db.query(ImageGeneration).filter(ImageGeneration.user_id == user.id).first())
    db.commit()
    minted = []
    real = confirm_store.mint_chat_approved
    monkeypatch.setattr(confirm_store, "mint_chat_approved", lambda record: minted.append(record) or real(record))

    with pytest.raises(ToolError) as raised:
        await tools_images.generate_image(prompt="a lime", variants=2)

    body = error(raised)
    assert body["code"] == "rate_limited" and 1 <= body["retry_after"] <= 3600
    assert minted == []
    assert (await tools_images.generate_image(prompt="a lime"))["status"] == "quote"  # one still fits


def test_a_coded_limit_with_only_its_code_is_answered_by_its_code_and_fields(db):
    """The web's own limiter raise (``_require_hourly_room``), translated for MCP and
    REST: never the reconnect sentence a bare dict detail falls back to."""
    user = make_user(db)
    _fill_the_hour(db, user)
    with pytest.raises(HTTPException) as raised:
        jobs._require_hourly_room(db, user.id)

    body = errors.error_body(raised.value)
    assert body["code"] == "rate_limited" and body["retry_after"] >= 1
    assert "reconnect" not in body["message"].lower() and "reconnect_url" not in body


async def test_a_token_of_another_user_is_refused_without_burning_it(db, monkeypatch, writer, provider):
    user, _connection = writer
    quote = await tools_images.generate_image(prompt="a lime")
    token = quote["confirmation_token"]

    other = make_user(db)
    make_credit_purchase(db, other, credits=100)
    as_caller(monkeypatch, db, other)
    with pytest.raises(ToolError) as raised:
        await tools_images.generate_image(confirmation_token=token)

    assert error(raised)["code"] == "confirmation_mismatch"
    assert _state(token) == "approved" and provider["enqueued"] == []


async def test_the_call_log_keeps_a_tokens_length_only(db, writer, provider):
    quote = await tools_images.generate_image(prompt="a lime")
    token = quote["confirmation_token"]
    await tools_images.generate_image(confirmation_token=token)

    db.expire_all()
    rows = db.query(McpCallLog).filter(McpCallLog.tool == "generate_image").all()
    assert len(rows) == 2
    for row in rows:
        assert token not in (row.response_text or "") and token not in str(row.args)
    started = next(r for r in rows if r.args.get("confirmation_token"))
    assert started.args["confirmation_token"] == f"[redacted:len={len(token)}]"
    quoted = next(r for r in rows if not r.args.get("confirmation_token"))
    assert f"[redacted:len={len(token)}]" in quoted.response_text and "price_credits" in quoted.response_text


async def test_rest_answers_the_hourly_limit_429_with_retry_after(fastapi_app, db, fake_redis, provider):
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    make_x_connection(db, user, platform_user_id="1", platform_username="me")
    _, key = api_keys.create_key(db, user, name="t085", scopes=[])
    headers = {"Authorization": f"Bearer {key}"}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(fastapi_app), base_url="http://test") as client:
        quote = await client.post("/api/v1/images/quote", headers=headers, json={"prompt": "a lime"})
        assert quote.status_code == 200, quote.text
        token = quote.json()["confirmation_token"]
        _fill_the_hour(db, user)
        refused = await client.post("/api/v1/images", headers=headers, json={"confirmation_token": token})

    assert refused.status_code == 429, refused.text
    body = refused.json()
    assert body["code"] == "rate_limited" and body["retry_after"] >= 1
    assert refused.headers["Retry-After"] == str(body["retry_after"])
    assert _state(token) == "approved"
