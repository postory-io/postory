"""Every tool result travels ONCE — end to end, over a real client.

``StructuredContentStrip`` (``app/mcp/result_middleware.py``) and
``output_schema=None`` (``server.register_tools``) are one mechanism with two
halves, and each half alone is broken: a schema with no structured content is
an SDK error ("outputSchema defined but no structured output returned"), and a
strip that is never installed leaves every dict on the wire twice — the content
block AND ``structuredContent`` — which is what ChatGPT feeds to the model.

Nothing else holds it. The middleware's own unit shape says what the class
returns; only a call through ``fastmcp.Client`` says what a CLIENT receives,
and only the production server says the two halves are really paired there.
"""

from __future__ import annotations

import json

from fastmcp import Client, FastMCP

from app.mcp.result_middleware import StructuredContentStrip
from app.mcp.server import mcp as production_mcp


def _server() -> FastMCP:
    """A server built the way ``server.py`` builds the real one."""
    server = FastMCP(name="strip-test", middleware=[StructuredContentStrip()])

    async def echo_dict(value: str) -> dict:
        """A dict-returning read, like every tool on the real surface."""
        return {"value": value, "items": [1, 2], "nested": {"ok": True}}

    async def always_fails() -> dict:
        """The other path: an error result, which is text-only already."""
        raise ValueError("no")

    server.tool(echo_dict, output_schema=None)
    server.tool(always_fails, output_schema=None)
    return server


async def test_a_client_receives_the_dict_once_and_an_error_stays_an_error():
    async with Client(_server()) as client:
        result = await client.call_tool("echo_dict", {"value": "hi"})

        assert result.structured_content is None, (
            "structuredContent is the SECOND copy of the same dict: with it, "
            "every read costs the model's context twice over."
        )
        # The half that must stay: it is what every client renders, what the
        # error path already uses, and what our wire-level tests parse.
        assert len(result.content) == 1
        assert json.loads(result.content[0].text) == {
            "value": "hi", "items": [1, 2], "nested": {"ok": True},
        }
        assert result.is_error is False

        failed = await client.call_tool("always_fails", {}, raise_on_error=False)
        assert failed.is_error is True
        assert failed.structured_content is None
        assert failed.content and failed.content[0].text


async def test_the_production_server_installs_both_halves():
    """The pairing, on the server the app actually mounts.

    A tool registered by hand (``mcp.tool(fn)`` without ``output_schema=None``)
    would publish a generic ``outputSchema``, and the SDK would then REFUSE
    every one of its results for having no structured content — a tool that
    fails only over the wire, where no unit test of ours looks.
    """
    assert any(
        isinstance(m, StructuredContentStrip) for m in production_mcp.middleware
    ), "the strip is not installed on the server main.py mounts"

    with_schema = [
        tool.name
        for tool in await production_mcp.list_tools()
        # ``output_schema`` is the field name under mcp 2.x (fastmcp 4); the
        # camelCase spelling still answers through fastmcp's compat shim, but
        # only with a deprecation warning, and it is the WIRE that is camelCase
        # (``by_alias``), not the model.
        if (tool.to_mcp_tool() if hasattr(tool, "to_mcp_tool") else tool).output_schema
    ]
    assert not with_schema, (
        f"{with_schema} publish an outputSchema; with the strip installed the "
        "SDK refuses their results. Register through server.register_tools."
    )


# --------------------------------------------------------------------------- #
# The one per-tool branch: a tool with an in-chat card (mcp/widgets)
# --------------------------------------------------------------------------- #
_POSTS_BODY = {
    "items": [{
        "id": "1", "text": "hi <b>there</b>", "timestamp": "2026-09-20T10:00:00Z",
        "permalink": "https://x.com/me/status/1", "views": 10, "likes": 2,
        "replies": 1, "reposts": 0, "quotes": 0,
        "media_urls": ["https://pbs.twimg.com/media/a.jpg"], "media_type": "IMAGE",
    }],
    "has_more": False,
    "acting_as": {"postory": "me@example.com", "x": "me", "plan": "pro"},
}


def _widget_server(middleware: list) -> FastMCP:
    """Stub tools under the REAL card tools' names: the branch keys on the name."""
    server = FastMCP(name="widget-strip-test", middleware=middleware)

    async def list_posts(limit: int = 20, cursor: str | None = None, sort: str = "recent") -> dict:
        return json.loads(json.dumps(_POSTS_BODY))

    async def list_scheduled(status: str = "active") -> dict:
        raise ValueError("refused")

    server.tool(list_posts, output_schema=None)
    server.tool(list_scheduled, output_schema=None)
    return server


async def test_a_card_tool_keeps_its_content_and_adds_the_payload_in_meta():
    from app.mcp.widgets import PAYLOAD_KEY

    args = {"limit": 5, "sort": "likes", "cursor": "abc"}
    async with Client(_widget_server([])) as bare:
        before = await bare.call_tool("list_posts", args)
    async with Client(_widget_server([StructuredContentStrip()])) as client:
        result = await client.call_tool("list_posts", args)
        failed = await client.call_tool("list_scheduled", {}, raise_on_error=False)
        plain = await client.call_tool("list_posts", {})

    # What the model reads is byte-for-byte what it read before the card.
    assert [c.text for c in result.content] == [c.text for c in before.content]
    assert result.structured_content is None
    payload = result.meta[PAYLOAD_KEY]
    assert payload["widget"] == "posts" and payload["sort"] == "likes"
    # The call's own filters, so "Load more" re-calls the same read; never the
    # cursor, and never a charged refresh (payload_common._args).
    assert payload["args"] == {"limit": 5, "sort": "likes", "refresh": False}
    assert payload["account"] == {"handle": "me", "platform": "x"}  # no caller row: no face
    assert "me@example.com" not in json.dumps(payload)
    assert payload["items"][0]["thumbnail"] == "https://pbs.twimg.com/media/a.jpg"
    assert plain.meta[PAYLOAD_KEY]["args"] == {"refresh": False}

    # An error result is unchanged: text only, no card payload.
    assert failed.is_error is True
    assert failed.structured_content is None
    assert PAYLOAD_KEY not in (failed.meta or {})


async def test_a_display_only_start_tool_carries_its_card_in_meta_only():
    """A mutating host (``answer_replies``) gets the same one-copy
    treatment: the model's JSON unchanged, the card's payload in ``_meta``,
    ``structuredContent`` None, and no token copied into the payload."""
    from app.mcp.widgets import PAYLOAD_KEY

    from app.mcp.widgets.dev.fixtures_replies import answer_plan_body

    body = answer_plan_body(approval=False)
    body["confirmation_token"] = "never"
    server = FastMCP(name="start-strip-test", middleware=[StructuredContentStrip()])

    async def answer_replies(confirmation_token: str) -> dict:
        return dict(body)

    server.tool(answer_replies, output_schema=None)
    async with Client(server) as client:
        result = await client.call_tool("answer_replies", {"confirmation_token": "t"})

    assert result.structured_content is None
    assert json.loads(result.content[0].text) == body
    payload = result.meta[PAYLOAD_KEY]
    assert payload["widget"] == "reply_answers"
    assert payload["args"] == {}
    text = json.dumps(payload)
    assert "confirmation_token" not in text and "never" not in text and "me@example.com" not in text


async def test_a_tool_without_a_card_gets_no_payload():
    from app.mcp.widgets import PAYLOAD_KEY

    async with Client(_server()) as client:
        result = await client.call_tool("echo_dict", {"value": "hi"})
    assert PAYLOAD_KEY not in (result.meta or {})


async def test_only_chatgpt_reads_what_its_card_shows(monkeypatch):
    """ChatGPT wrote every post out again under its card (live 12-12): its answer says the card shows them."""
    from app.mcp import card_host, result_middleware

    async def card(context, result):
        return {"postory.io/widget": {"widget": "post_cards"}}, None

    monkeypatch.setattr(result_middleware, "_card", card)
    server = FastMCP(name="card-note-test", middleware=[StructuredContentStrip()])

    async def create_draft() -> dict:
        return {"id": "1", "text": "кава"}

    async def list_posts() -> dict:
        return {"items": []}

    async def generate_video() -> dict:
        return {"status": "quote"}

    server.tool(generate_video, output_schema=None)
    server.tool(create_draft, output_schema=None)
    server.tool(list_posts, output_schema=None)
    read = {}
    for family in ("chatgpt", "claude"):
        monkeypatch.setattr(card_host, "_client_id", lambda family=family: f"{family}-web")
        monkeypatch.setattr(card_host, "_family", lambda cid: cid.split("-")[0])
        async with Client(server) as client:
            read[family] = [(await client.call_tool(name, {})).content[0].text
                            for name in ("create_draft", "list_posts", "generate_video")]
    assert read["claude"] == ['{"id":"1","text":"кава"}', '{"items":[]}', '{"status":"quote"}']
    draft, posts, price = read["chatgpt"]
    assert json.loads(draft) == {"id": "1", "text": "кава", "card": card_host.CHATGPT_POSTS_SHOWN}
    assert "кава" in draft  # no \\uXXXX: the model pays for every character
    assert posts == '{"items":[]}'
    assert json.loads(price) == {"status": "quote", "card": card_host.CHATGPT_PRICE_SHOWN}
