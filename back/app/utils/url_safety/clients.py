"""httpx clients for a server a stranger names that is no plain GET: an API talked to with POST, uploads and headers.

``fetchers`` walks redirects for a page; a connector (a Mastodon server, a Bluesky PDS) needs the whole client. These
two are ``httpx.Client`` / ``httpx.AsyncClient`` whose every response is read here, under the same bounds
(``bounds``): no compressed body, at most ``max_bytes``, and a total deadline of :data:`DEADLINE_FACTOR` times the
request's own longest timeout — so an upload given a long timeout keeps a long total. The caller passes the pinned
transport and leaves redirects off.

A bound that breaks is an ``httpx.ReadError`` (a deadline ``httpx.ReadTimeout``), never a ``ValueError``: to a
connector an answer it cannot read is a lost answer, which its ``except httpx.HTTPError`` already handles.
"""

from __future__ import annotations

import httpx

from app.utils.url_safety import (
    DEFAULT_MAX_BYTES,
    ResponseTooLargeError,
    UnsupportedContentEncodingError,
    _check_deadline,
    _deadline_from,
    bind_deadline,
)
from app.utils.url_safety.bounds import (
    bind_raw_stream,
    budget_source,
    fail_after,
    reject_content_encoding,
    reject_declared_size,
)

#: A request's total time, in its own longest timeout (httpx's bounds one read or write, never the whole).
DEADLINE_FACTOR = 4


def _deadline(request: httpx.Request) -> float | None:
    limits = [v for v in (request.extensions.get("timeout") or {}).values() if v]
    return _deadline_from(max(limits) * DEADLINE_FACTOR) if limits else None


class _Body:
    """One response's body, refused from its headers or counted as it comes."""

    def __init__(self, response: httpx.Response, url: str, max_bytes: int, deadline: float | None, *, is_async: bool):
        reject_content_encoding(response)
        reject_declared_size(response, url, max_bytes)
        bind_raw_stream(response, url, max_bytes, False, deadline, is_async=is_async)
        self._response, self._url, self._max, self._deadline = response, url, max_bytes, deadline
        self._chunks: list[bytes] = []
        self._total = 0

    def add(self, chunk: bytes) -> None:
        _check_deadline(self._deadline, self._url)
        self._total += len(chunk)
        if self._total > self._max:
            raise ResponseTooLargeError(self._url, self._max)
        self._chunks.append(chunk)

    def keep(self) -> None:
        self._response._content = b"".join(self._chunks)  # what ``Response.read`` would set (``fetchers._store_body``)


def _refused(exc: Exception, request: httpx.Request) -> httpx.ReadError:
    return httpx.ReadError(str(exc), request=request)


class BoundedClient(httpx.Client):
    def __init__(self, *, max_bytes: int = DEFAULT_MAX_BYTES, **kwargs):
        super().__init__(**kwargs)
        self._max_bytes = max_bytes

    def send(self, request: httpx.Request, *, stream: bool = False, **kwargs) -> httpx.Response:
        request.headers["Accept-Encoding"] = "identity"
        deadline, url = _deadline(request), str(request.url)
        with bind_deadline(budget_source(deadline)):
            response = super().send(request, stream=True, **kwargs)
            try:
                body = _Body(response, url, self._max_bytes, deadline, is_async=False)
                for chunk in response.iter_bytes():
                    body.add(chunk)
                body.keep()
            except (ResponseTooLargeError, UnsupportedContentEncodingError) as exc:
                raise _refused(exc, request) from exc
            finally:
                response.close()
        return response


class BoundedAsyncClient(httpx.AsyncClient):
    def __init__(self, *, max_bytes: int = DEFAULT_MAX_BYTES, **kwargs):
        super().__init__(**kwargs)
        self._max_bytes = max_bytes

    async def send(self, request: httpx.Request, *, stream: bool = False, **kwargs) -> httpx.Response:
        request.headers["Accept-Encoding"] = "identity"
        deadline, url = _deadline(request), str(request.url)
        with bind_deadline(budget_source(deadline)):
            try:
                with fail_after(deadline):
                    response = await super().send(request, stream=True, **kwargs)
                    try:
                        body = _Body(response, url, self._max_bytes, deadline, is_async=True)
                        async for chunk in response.aiter_bytes():
                            body.add(chunk)
                        body.keep()
                    finally:
                        await response.aclose()
            except TimeoutError as exc:
                raise httpx.ReadTimeout(f"Total request deadline exceeded: {url}", request=request) from exc
            except (ResponseTooLargeError, UnsupportedContentEncodingError) as exc:
                raise _refused(exc, request) from exc
        return response
