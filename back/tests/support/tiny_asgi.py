"""A trivial ASGI app for launcher tests: answers every request with its worker's pid."""

import asyncio
import os


async def app(scope, receive, send):
    if scope["type"] != "http":
        return
    await asyncio.sleep(0.002)  # a request is in flight for a moment, like a real one
    body = f"pid={os.getpid()}".encode()
    await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})
