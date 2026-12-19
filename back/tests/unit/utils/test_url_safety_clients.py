"""``url_safety.BoundedClient`` / ``BoundedAsyncClient``: a connector's whole client under the fetchers' bounds."""

from __future__ import annotations

import httpx
import pytest

from app.utils import url_safety
from app.utils.url_safety import BoundedAsyncClient, BoundedClient

URL = "https://api.example/x"


def _slow(clock):
    def chunks():
        for _ in range(10):
            clock["now"] += 20
            yield b"x"
    return chunks()


def _answer(kind, clock):
    if kind == "declared":
        return httpx.Response(200, headers={"content-length": "999"}, content=b"x" * 999)
    if kind == "streamed":
        return httpx.Response(200, content=(b"x" * 60 for _ in range(5)))
    if kind == "gzip":
        return httpx.Response(200, headers={"content-encoding": "gzip"}, content=b"")
    return httpx.Response(200, content=_slow(clock))


@pytest.fixture()
def clock(monkeypatch):
    class Time:
        now = {"now": 0.0}

        @classmethod
        def monotonic(cls):
            return cls.now["now"]

    Time.now["now"] = 0.0
    monkeypatch.setattr(url_safety, "time", Time)
    return Time.now


@pytest.mark.parametrize("kind,error", [
    ("declared", httpx.ReadError), ("streamed", httpx.ReadError), ("gzip", httpx.ReadError), ("slow", httpx.ReadTimeout),
])
def test_an_answer_past_a_bound_is_a_lost_answer(clock, kind, error):
    transport = httpx.MockTransport(lambda request: _answer(kind, clock))
    with BoundedClient(transport=transport, timeout=15, max_bytes=100) as client:
        with pytest.raises(error):
            client.post(URL, json={})


def test_an_answer_inside_them_reads_as_ever(clock):
    seen = []

    def handle(request):
        seen.append(request)
        return httpx.Response(201, json={"a": 1}, headers={"DPoP-Nonce": "n"})

    with BoundedClient(transport=httpx.MockTransport(handle), timeout=15) as client:
        response = client.post(URL, params={"q": "1"}, content=b"body")
    assert (response.status_code, response.json(), response.headers["dpop-nonce"]) == (201, {"a": 1}, "n")
    assert seen[0].headers["accept-encoding"] == "identity" and seen[0].content == b"body"
    assert seen[0].url.params["q"] == "1"


@pytest.mark.asyncio
async def test_the_async_client_keeps_the_same_bounds():
    async def body():
        for _ in range(5):
            yield b"x" * 60

    async with BoundedAsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, content=body())), timeout=15, max_bytes=100,
    ) as client:
        with pytest.raises(httpx.ReadError):
            await client.get(URL)
    async with BoundedAsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=[1]))) as client:
        assert (await client.get(URL)).json() == [1]


def test_a_name_with_no_address_is_not_safe(monkeypatch):
    monkeypatch.setattr(url_safety, "_resolve", lambda host: [])
    assert not url_safety.is_safe_url(URL)


@pytest.mark.parametrize("location,target", [
    ("/b", "https://api.example/b"), ("b", "https://api.example/a/b"), ("?q=1", "https://api.example/a/x?q=1"),
    ("//other.example/c", "https://other.example/c"), ("HTTPS://Other.example/c", "https://Other.example/c"),
    ("ftp://other.example/c", "ftp://other.example/c"),
])
def test_a_redirect_goes_where_a_browser_would(location, target):
    from app.utils.url_safety.fetchers import _redirect_target

    response = httpx.Response(302, headers={"location": location})
    assert _redirect_target("https://api.example/a/x", response) == target
