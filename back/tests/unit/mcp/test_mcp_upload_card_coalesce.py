"""One card per request, the parts with no database: the claim's
atomicity under parallel calls, and what each result carries in ``_meta``.

Prod rows 1136-1141: three ``attach_media_from_chat`` calls with
``files: null`` within 1.5 s, three drafts, one grant — three upload cards.
The draft side (real rows, uploads, Remove) is
``test_mcp_upload_card_multi.py``.
"""

from __future__ import annotations

import asyncio
import json
import threading
import uuid

from fastmcp import Client, FastMCP

from app.mcp import media_chat_ops, upload_tokens
from app.mcp.auth import McpCaller
from app.mcp.result_middleware import StructuredContentStrip
from app.mcp.widgets import PAYLOAD_KEY
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

POSTS = [str(uuid.uuid4()) for _ in range(3)]


def _caller(user_id=None, grant_id=None) -> McpCaller:
    return McpCaller(user_id=user_id or uuid.uuid4(), is_admin=False,
                     grant_id=grant_id or uuid.uuid4(), client_id="client-probe")


def _claim(caller: McpCaller, post_id: str, part: int = 1):
    return upload_tokens.claim(user_id=caller.user_id, grant_id=caller.grant_id,
                               post_id=post_id, part=part)


def test_parallel_calls_open_exactly_one_card(fake_redis):
    caller = _caller()
    start = threading.Barrier(len(POSTS))
    outcomes: dict = {}

    def call(post_id):
        start.wait()
        outcomes[post_id] = _claim(caller, post_id)

    threads = [threading.Thread(target=call, args=(p,)) for p in POSTS]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    winners = [p for p, held in outcomes.items() if held is None]
    assert len(winners) == 1
    joined = [held for held in outcomes.values() if held is not None]
    assert len({held["card"] for held in joined}) == 1
    assert all(held["post"] == winners[0] for held in joined)
    extras = upload_tokens.extra_targets(joined[0]["card"])
    assert sorted(p for p, _part in extras) == sorted(p for p in POSTS if p != winners[0])


def test_a_retry_adds_nothing_and_another_part_opens_its_own(fake_redis):
    caller = _caller()
    assert _claim(caller, POSTS[0]) is None
    held = _claim(caller, POSTS[0])
    assert held["post"] == POSTS[0]
    assert _claim(caller, POSTS[1]) == held and _claim(caller, POSTS[1]) == held
    assert upload_tokens.extra_targets(held["card"]) == [(POSTS[1], 1)]
    # A thread's part 2 takes other images: its own card, nothing joined.
    assert _claim(caller, POSTS[0], part=2) is None
    assert upload_tokens.extra_targets(held["card"]) == [(POSTS[1], 1)]


def test_the_window_is_per_user_and_grant(fake_redis):
    caller = _caller()
    assert _claim(caller, POSTS[0]) is None
    assert _claim(_caller(user_id=caller.user_id), POSTS[1]) is None
    assert _claim(_caller(grant_id=caller.grant_id), POSTS[2]) is None
    assert all(fake_redis.zcard(k) == 0 for k in fake_redis.keys("mcp:upload_targets:*"))


def test_a_join_keeps_the_window_open_and_the_targets_as_long_as_a_token(fake_redis):
    caller = _caller()
    _claim(caller, POSTS[0])
    held = _claim(caller, POSTS[1])
    [holder] = fake_redis.keys("mcp:upload_card:*")
    assert 0 < fake_redis.ttl(holder) <= upload_tokens.HOLD_SECONDS
    targets = f"mcp:upload_targets:{held['card']}"
    assert upload_tokens.HOLD_SECONDS < fake_redis.ttl(targets) <= upload_tokens.TOKEN_TTL_SECONDS
    fake_redis.delete(holder)  # what the TTL does
    assert _claim(caller, POSTS[2]) is None


# --------------------------------------------------------------------------- #
# Through the server: one result carries the card, the others none
# --------------------------------------------------------------------------- #
def _server(caller: McpCaller) -> FastMCP:
    """``attach_media_from_chat``'s answer for a card call — the real claim and
    result body, no draft rows — behind the real result strip."""
    server = FastMCP(name="coalesce-test", middleware=[StructuredContentStrip()])

    async def attach_media_from_chat(post_id: str) -> dict:
        shared = media_chat_ops._join_open_card(caller, post_id, 1)
        body = media_chat_ops.result_body(
            post_id=post_id, part=1, platform="x", attached=[], failed=[],
            draft=None, shas=[], asked=False, shared=shared,
        )
        body.pop("content_shas")
        return body

    server.tool(attach_media_from_chat, output_schema=None)
    return server


async def test_parallel_results_show_one_card_and_two_text_only(fake_redis, monkeypatch):
    caller = _caller()
    monkeypatch.setattr("app.mcp.auth.resolve_caller", lambda: caller)
    async with Client(_server(caller)) as client:
        results = await asyncio.gather(*(
            client.call_tool("attach_media_from_chat", {"post_id": p}) for p in POSTS
        ))

    cards = [r for r in results if "upload" in (r.meta or {}).get(PAYLOAD_KEY, {})]
    assert len(cards) == 1
    [card] = cards
    text = json.loads(card.content[0].text)
    assert text["upload_card"] is True
    for other in (r for r in results if r is not card):
        body = json.loads(other.content[0].text)
        assert body["status"] == "awaiting_upload" and body["upload_card"] is False
        assert body["upload_card_in_other_call"] is True
        assert body["upload_card_post_id"] == text["post_id"]
        # Nothing to upload with: no token, only the one-line "shared" state.
        payload = other.meta[PAYLOAD_KEY]
        assert payload["state"] == "shared" and "upload" not in payload
    # The one token reaches all three drafts.
    record = upload_tokens.load(card.meta[PAYLOAD_KEY]["upload"]["token"])
    assert record["post_id"] == text["post_id"] and record["card_id"]
    joined = {p for p, _part in upload_tokens.extra_targets(record["card_id"])}
    assert joined == set(POSTS) - {text["post_id"]}
    assert len(fake_redis.keys("mcp:upload:*")) == 1


async def test_sequential_calls_show_one_card(fake_redis, monkeypatch):
    caller = _caller()
    monkeypatch.setattr("app.mcp.auth.resolve_caller", lambda: caller)
    async with Client(_server(caller)) as client:
        results = [await client.call_tool("attach_media_from_chat", {"post_id": p}) for p in POSTS]
    with_token = ["upload" in r.meta[PAYLOAD_KEY] for r in results]
    assert with_token == [True, False, False]


def test_a_redis_outage_falls_back_to_a_card_per_call(fake_redis, monkeypatch):
    def broken():
        raise RuntimeError("redis down")

    monkeypatch.setattr(upload_tokens, "_redis", broken)
    assert media_chat_ops._join_open_card(_caller(), POSTS[0], 1) is None
