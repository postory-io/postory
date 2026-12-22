"""A fake local AI bridge (``local_ai/README.md``'s contract) on the suite's respx router, and the
switch that turns the local subscription mode on for one test (``services/llm/local_ai``).

No model is called: every ``/generate`` answer is the lines a test scripts. Every provider of the backend's
registry (``local_ai_contracts.PROVIDERS``) is ready and enabled unless a test says otherwise.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Optional

import httpx
import pytest

URL = "http://bridge.test"
HEADER = "X-Postory-Local-AI"


def done(text: str = "Hello", *, tool_calls: Optional[list] = None, structured: Any = None,
         model: str = "claude-sonnet-5-6", input_tokens: int = 1200, overhead_tokens: int = 1000,
         output_tokens: int = 12) -> dict:
    return {"type": "done", "text": text, "tool_calls": tool_calls or [], "structured": structured,
            "model": model, "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens,
                                      "cached_input_tokens": 0, "overhead_tokens": overhead_tokens}}


def _providers() -> tuple[str, ...]:
    """The providers the fake bridge serves: Ollama is reached on its own server, never through the bridge."""
    from app.services.llm.local_ai_contracts import BRIDGE_PROVIDERS

    return BRIDGE_PROVIDERS


#: A finished clip's bytes as ``/video/result`` serves them (an MP4 ``ftyp`` box first).
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 16


@dataclass
class FakeBridge:
    states: dict = field(default_factory=lambda: {name: "ready" for name in _providers()})
    resets_at: Optional[str] = None
    lines: list = field(default_factory=lambda: [done()])
    generate_status: int = 200
    search_answer: dict = field(default_factory=lambda: {
        "content": "Postory is a social media studio [1].",
        "sources": [{"url": "https://a.example/x", "title": "A"}, {"url": "https://youtube.com/watch?v=1", "title": "Y"}],
    })
    #: ``/image``'s picture, or the ``{"code", "message"}`` it fails with.
    image_png: bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
    image_error: Optional[dict] = None
    #: ``/video`` jobs by id: ``{"state", "error", "mp4"}`` (a test moves one to done or failed); ``/video`` itself
    #: answers ``video_start_error`` (``{"code", "message"}``) instead when set.
    videos: dict = field(default_factory=dict)
    video_start_error: Optional[dict] = None
    requests: list = field(default_factory=list)

    def bodies(self, path: str) -> list[dict]:
        return [body for p, body in self.requests if p == path]

    def _handle(self, request: httpx.Request) -> httpx.Response:
        assert request.method == "POST" and request.headers.get(HEADER) == "1"
        body = json.loads(request.content or b"{}")
        self.requests.append((request.url.path, body))
        if request.url.path == "/status":
            return httpx.Response(200, json={"providers": {
                name: {"state": state, "resets_at": self.resets_at if state == "limited" else None,
                       "detail": None, "account": None}
                for name, state in self.states.items()}})
        if request.url.path == "/generate":
            return httpx.Response(self.generate_status, content="\n".join(json.dumps(x) for x in self.lines).encode())
        if request.url.path == "/image":
            if self.image_error:
                return httpx.Response(200, json={"error": self.image_error})
            return httpx.Response(200, content=self.image_png,
                                  headers={"content-type": "image/png", "x-image-model": "gpt-5.5"})
        if request.url.path == "/video":
            if self.video_start_error:
                return httpx.Response(200, json={"error": self.video_start_error})
            job_id = f"job-{len(self.videos) + 1}"
            self.videos[job_id] = {"state": "running", "error": None, "mp4": MP4}
            return httpx.Response(200, json={"job_id": job_id})
        if request.url.path.startswith("/video/"):
            job = self.videos.get(body.get("job_id"))
            if job is None:  # unknown, acknowledged, expired or lost in a bridge restart
                return httpx.Response(404, json={"error": {"code": "bad_request", "message": "No such video job."}})
            if request.url.path == "/video/status":
                return httpx.Response(200, json={"state": job["state"], **({"error": job["error"]} if job["error"] else {})})
            if request.url.path == "/video/result":
                if job["state"] != "done":
                    return httpx.Response(409, json={"error": {"code": "unavailable", "message": "Not made yet."}})
                return httpx.Response(200, content=job["mp4"], headers={"content-type": "video/mp4"})
            if request.url.path == "/video/ack":
                del self.videos[body["job_id"]]
                return httpx.Response(200, json={"ok": True})
        return httpx.Response(200, json=self.search_answer)


def turn_on(monkeypatch: pytest.MonkeyPatch, router, *, default: str = "") -> FakeBridge:
    """The mode on (the URL set, ``development``, the adapter importable) against a fresh fake bridge."""
    from app.config import settings
    monkeypatch.setattr(settings, "local_ai_bridge_url", URL)
    monkeypatch.setattr(settings, "environment", "development")
    reset(monkeypatch)
    from app.services.llm import local_ai_access
    # Existing seam tests explicitly opt in through this fixture. Tests of disabled access override it.
    monkeypatch.setattr(local_ai_access, "_ALLOWED", __import__("contextvars").ContextVar(
        "test_local_permissions", default=_providers()))
    from local_ai import catalogue
    monkeypatch.setattr(catalogue, "STATUS_TTL_S", 0.0)  # each read sees the fake's states now
    fake = FakeBridge()
    for path in ("/status", "/generate", "/search", "/image", "/video", "/video/status", "/video/result", "/video/ack"):
        router.post(f"{URL}{path}").mock(side_effect=fake._handle)
    return fake


def reset(monkeypatch: pytest.MonkeyPatch) -> None:
    """Forget the cached adapter import and the cached ``/status``."""
    from app.services.llm import local_ai_access, local_ai_loader
    monkeypatch.setattr(local_ai_access, "_ALLOWED", __import__("contextvars").ContextVar("test_local_permissions_off", default=()))
    monkeypatch.setattr(local_ai_loader, "_ADAPTER", None)
    monkeypatch.setattr(local_ai_loader, "_ADAPTER_READ", False)
    from local_ai import catalogue
    monkeypatch.setattr(catalogue, "_STATUS", {})
