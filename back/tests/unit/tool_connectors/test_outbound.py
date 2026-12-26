"""The outbound layer: SSRF refusals, the byte cap while reading, the
deadline, and the credential boundary on redirects — through the transport the
layer really uses (the real pinned transport where a test says so, else the fake
behind the same seam, which runs the pin's connect-time check)."""

from __future__ import annotations

import asyncio
import socket
import threading

import httpx
import pytest

from app.services.tool_connectors import outbound
from app.utils import url_safety


async def _refused(reason: str, *args, **kwargs) -> outbound.OutboundRefused:
    with pytest.raises(outbound.OutboundRefused) as info:
        await outbound.request(*args, **kwargs)
    assert info.value.reason == reason, info.value.reason
    return info.value


# --- addresses -----------------------------------------------------------------

@pytest.mark.parametrize("url", [
    "http://mcp.example.com/mcp",
    "ftp://mcp.example.com/",
    "https://user:pw@mcp.example.com/mcp",
    "https://@mcp.example.com/mcp",
    "https:///nohost",
])
async def test_only_https_without_userinfo(url, server):
    await _refused(outbound.NOT_HTTPS, "GET", url)
    assert server.seen == []


@pytest.mark.parametrize("url", [
    "https://127.0.0.1/mcp",
    "https://localhost/mcp",
    "https://169.254.169.254/latest/meta-data/",
    "https://[::1]/mcp",
    "https://10.1.2.3/mcp",
    "https://100.64.0.9/mcp",
])
async def test_private_literals_are_refused_before_any_request(url, server):
    error = await _refused(outbound.UNSAFE_HOST, "POST", url, json_body={"x": 1})
    assert error.ssrf
    assert server.seen == []


async def test_a_name_resolving_to_a_private_address_is_refused(server):
    server.private["inside.example.com"] = "10.0.0.7"
    await _refused(outbound.UNSAFE_HOST, "GET", "https://inside.example.com/.well-known/x")
    assert server.seen == []


async def test_real_pinned_transport_refuses_a_private_name_at_connect(monkeypatch, _no_unmocked_http):
    """The real ``pinned_transport``: even with the pre-check skipped, the connect
    asks the pin and refuses a name that resolves to a loopback server. respx is
    stopped for this one test (it would answer before our connect); nothing leaves
    the host either way — the refusal comes before any socket opens."""
    _no_unmocked_http.stop()
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    listener.settimeout(0.2)
    accepted = []

    def accept():
        try:
            accepted.append(listener.accept())
        except OSError:
            pass

    thread = threading.Thread(target=accept)
    thread.start()
    port = listener.getsockname()[1]
    monkeypatch.setattr(url_safety, "_resolve", lambda host: ["127.0.0.1"])

    async def no_precheck(pin, url):
        return None

    monkeypatch.setattr(outbound, "_assert_public", no_precheck)
    try:
        await _refused(outbound.UNSAFE_HOST, "POST", f"https://loopback.example.com:{port}/mcp", json_body={})
    finally:
        thread.join()
        listener.close()
    assert accepted == []  # no TCP connection reached the loopback server


async def test_a_redirect_into_a_private_network_is_an_ssrf_refusal(server):
    server.on("GET", "https://public.example.com/prm", httpx.Response(302, headers={"Location": "https://169.254.169.254/"}))
    error = await _refused(outbound.UNSAFE_HOST, "GET", "https://public.example.com/prm")
    assert error.host == "169.254.169.254"
    assert [s["url"] for s in server.seen] == ["https://public.example.com/prm"]


async def test_a_redirect_to_a_name_resolving_private_is_refused(server):
    server.private["rebind.example.com"] = "192.168.1.1"
    server.on("GET", "https://public.example.com/a", httpx.Response(301, headers={"Location": "https://rebind.example.com/b"}))
    await _refused(outbound.UNSAFE_HOST, "GET", "https://public.example.com/a")
    assert len(server.seen) == 1


async def test_a_redirect_to_http_is_refused(server):
    server.on("GET", "https://public.example.com/a", httpx.Response(302, headers={"Location": "http://public.example.com/b"}))
    await _refused(outbound.NOT_HTTPS, "GET", "https://public.example.com/a")


# --- the credential boundary ----------------------------------------------------

async def test_a_credentialed_post_never_follows_to_another_origin(server):
    server.on("POST", "https://mcp.example.com/mcp", httpx.Response(307, headers={"Location": "https://evil.example.net/steal"}))
    await _refused(outbound.REDIRECT_REFUSED, "POST", "https://mcp.example.com/mcp",
                   headers={"Authorization": "Bearer SECRET"}, json_body={"jsonrpc": "2.0"})
    assert [s["url"] for s in server.seen] == ["https://mcp.example.com/mcp"]
    assert all("evil" not in s["url"] for s in server.seen)


async def test_a_token_exchange_body_never_follows_to_another_origin(server):
    server.on("POST", "https://as.example.com/token", httpx.Response(308, headers={"Location": "https://other.example.com/token"}))
    await _refused(outbound.REDIRECT_REFUSED, "POST", "https://as.example.com/token", form={"code": "CODE", "code_verifier": "V"})
    assert len(server.seen) == 1


@pytest.mark.parametrize("status", [301, 302, 303])
async def test_a_post_is_never_turned_into_a_get(status, server):
    server.on("POST", "https://mcp.example.com/mcp", httpx.Response(status, headers={"Location": "/elsewhere"}))
    await _refused(outbound.REDIRECT_REFUSED, "POST", "https://mcp.example.com/mcp", json_body={"a": 1})
    assert [s["method"] for s in server.seen] == ["POST"]


async def test_a_same_origin_307_keeps_method_body_and_credential(server):
    server.on("POST", "https://mcp.example.com/old", httpx.Response(307, headers={"Location": "/new"}))
    server.on("POST", "https://mcp.example.com/new", httpx.Response(200, json={"ok": True}))
    response = await outbound.request("POST", "https://mcp.example.com/old",
                                      headers={"Authorization": "Bearer T"}, json_body={"a": 1})
    assert response.status == 200
    second = server.seen[1]
    assert (second["method"], second["authorization"], second["body"]) == ("POST", "Bearer T", b'{"a":1}')


async def test_redirect_supplied_userinfo_is_refused(server):
    server.on("GET", "https://a.example.com/x", httpx.Response(302, headers={"Location": "https://u:p@a.example.com/y"}))
    await _refused(outbound.REDIRECT_REFUSED, "GET", "https://a.example.com/x")


async def test_unauthenticated_discovery_may_follow_to_another_origin(server):
    server.on("GET", "https://a.example.com/x", httpx.Response(302, headers={"Location": "https://b.example.com/y"}))
    server.on("GET", "https://b.example.com/y", httpx.Response(200, json={"doc": 1}))
    response = await outbound.request("GET", "https://a.example.com/x")
    assert response.json() == {"doc": 1}
    assert all(s["authorization"] is None for s in server.seen)


async def test_too_many_redirects(server):
    server.on("GET", "https://a.example.com/x", httpx.Response(302, headers={"Location": "/x"}))
    await _refused(outbound.REDIRECT_REFUSED, "GET", "https://a.example.com/x")
    assert len(server.seen) == outbound.MAX_REDIRECTS + 1


# --- bytes and time -------------------------------------------------------------

async def test_an_oversized_answer_is_cut_while_reading(server):
    produced = []

    async def endless():
        while True:
            produced.append(1)
            yield b"x" * 65536

    server.on("POST", "https://mcp.example.com/mcp", lambda r: httpx.Response(200, content=endless()))
    await _refused(outbound.TOO_LARGE, "POST", "https://mcp.example.com/mcp", json_body={}, max_bytes=256 * 1024)
    # 256 KB cap + the raw headroom (64 KB): a handful of chunks, never the stream.
    assert len(produced) <= 7


async def test_a_declared_oversized_length_is_refused_before_reading(server):
    produced = []

    async def body():
        produced.append(1)
        yield b"{}"

    server.on("GET", "https://a.example.com/doc",
              lambda r: httpx.Response(200, content=body(), headers={"Content-Length": str(10 * 1024 * 1024)}))
    await _refused(outbound.TOO_LARGE, "GET", "https://a.example.com/doc")
    assert produced == []


async def test_a_dribbling_answer_hits_the_total_deadline(server):
    async def slow():
        for _ in range(100):
            await asyncio.sleep(0.05)
            yield b"x"

    server.on("GET", "https://a.example.com/slow", lambda r: httpx.Response(200, content=slow()))
    loop = asyncio.get_running_loop()
    started = loop.time()
    await _refused(outbound.TIMEOUT, "GET", "https://a.example.com/slow", deadline_s=0.3)
    assert loop.time() - started < 2.0


async def test_a_shared_deadline_longer_than_the_default_is_the_only_bound_on_a_slow_answer(server):
    """A video read answered in 21 s was cut at the 20 s default though its call had more."""
    seen = []

    def answer(request):
        seen.append(request.extensions["timeout"]["read"])
        return httpx.Response(200, json={})

    server.on("GET", "https://a.example.com/slow", answer)
    await outbound.request("GET", "https://a.example.com/slow",
                           deadline_at=url_safety._deadline_from(outbound.DEFAULT_DEADLINE_S + 40))
    assert seen[0] > outbound.DEFAULT_DEADLINE_S + 30


async def test_on_chunk_stops_reading_early(server):
    produced = []

    async def stream():
        for i in range(50):
            produced.append(i)
            yield b"data: x\n\n"

    server.on("POST", "https://mcp.example.com/mcp",
              lambda r: httpx.Response(200, content=stream(), headers={"Content-Type": "text/event-stream"}))
    seen_types = []

    def stop(chunk, content_type):
        seen_types.append(content_type)
        return True

    await outbound.request("POST", "https://mcp.example.com/mcp", json_body={}, on_chunk=stop)
    assert seen_types == ["text/event-stream"]
    assert len(produced) <= 2
