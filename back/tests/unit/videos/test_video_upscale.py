"""Recreate in 1080p and Seedance 2.5 Draft: the upscalers' prices and bodies, fal's
queue client read from its HTTP answers, the draft model's row, and the chat agent's upscale gate."""
from __future__ import annotations

import json
from decimal import Decimal

import httpx
import pytest

from app.services import ai_access
from app.services.videos import fal, generate, upscale
from app.services.videos.models import (
    UPSCALERS,
    get_model,
    model_label,
    upscaler_of,
)

pytestmark = pytest.mark.unit


# --------------------------------------------------------------------------- prices and sizes


def test_factor_brings_the_short_side_to_1080_within_flux_bounds():
    assert upscale.factor(480, 854) == Decimal("2.25")
    assert upscale.factor(720, 1280) == Decimal("1.5")
    assert upscale.factor(300, 400) == Decimal("3")  # 3.6 clamped
    assert upscale.factor(1000, 1000) == Decimal("1.5")  # 1.08 raised to the floor


def test_output_size_and_needs_upscale():
    assert upscale.output_size(UPSCALERS["bytedance_standard"], 480, 854) == (1080, 1922)
    assert upscale.needs_upscale(480, 854) and upscale.needs_upscale(720, 1280)
    assert not upscale.needs_upscale(1080, 1920) and not upscale.needs_upscale(None, 854)
    # Flux lands a few pixels short (1076 from 640 × 1.6875): that clip is 1080p, never offered again.
    assert not upscale.needs_upscale(1076, 1076) and upscale.needs_upscale(1060, 1886)


def test_unknown_upscaler_is_refused_and_none_is_standard():
    # A user's first, the cheapest: where a caller names none.
    assert upscale.get_upscaler(None).key == "bytedance_standard"
    with pytest.raises(Exception) as caught:
        upscale.get_upscaler("magic")
    assert caught.value.detail["code"] == "upscaler_unknown"
    # ByteDance Pro dropped; naming it is refused with the replacement, never run on another price.
    with pytest.raises(Exception) as retired:
        upscale.get_upscaler("bytedance_pro")
    assert retired.value.detail["code"] == "model_retired" and retired.value.detail["replacement"] == "flux"


def test_request_bodies():
    flux = upscale.request_body(UPSCALERS["flux"], "https://x/clip.mp4", 480, 854, 24, True)
    assert flux == {"model": "black-forest-labs/flux-video-upscale", "prompt": "Upscale this clip.",
                    "input_references": [{"type": "video_url", "video_url": {"url": "https://x/clip.mp4"}}],
                    "upscale_factor": 2.25, "creativity": 0}
    std = upscale.request_body(UPSCALERS["bytedance_standard"], "https://x/clip.mp4", 480, 854, 30, False)
    assert std["video_url"] == "https://x/clip.mp4" and std["target_resolution"] == "1080p"
    assert std["target_fps"] == 30 and std.get("enhancement_tier") != "pro"


def test_upscaler_rows_are_known_by_model_id():
    assert upscaler_of("fal-ai/bytedance-upscaler/standard").key == "bytedance_standard"
    assert upscaler_of("bytedance/seedance-2.6") is None
    assert model_label("black-forest-labs/flux-video-upscale") == "Flux Upscale"
    assert upscale.on_fal("fal-ai/bytedance-upscaler/standard") and not upscale.on_fal("black-forest-labs/flux-video-upscale")


# --------------------------------------------------------------------------- Seedance 2.5 Draft


def test_draft_row_is_480p_only_and_sent_as_seedance_2_5():
    draft = get_model("bytedance/seedance-2.5-draft")
    assert draft.resolutions == ("480p",)
    assert "1080p" in draft.summary
    body = generate.request_body(draft, prompt="a cat", aspect="9:16", seconds=4, resolution="480p", sound=True)
    assert body["model"] == "bytedance/seedance-2.5"


# --------------------------------------------------------------------------- fal's queue client


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def _fal_key(monkeypatch):
    monkeypatch.setattr(ai_access.settings, "fal_key", "test-key", raising=False)


def test_failure_codes_come_from_the_http_status():
    assert fal.failure_for(401) == fal.PROVIDER_UNAVAILABLE
    assert fal.failure_for(402) == fal.PROVIDER_UNAVAILABLE
    assert fal.failure_for(422) == "request_rejected"
    assert fal.failure_for(504) == "timeout"
    assert fal.failure_for(429) == "provider_error"
    assert fal.failure_for(500) == "provider_error"


def test_submit_sends_the_key_and_reads_the_request_id():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["authorization"]
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"request_id": "req-1"})

    with _client(handler) as client:
        assert fal.submit(upscale.FAL_ENDPOINT, {"video_url": "https://x"}, client=client) == "req-1"
    assert seen["auth"] == "Key test-key"
    assert seen["url"] == "https://queue.fal.run/fal-ai/bytedance-upscaler/upscale/video"


def test_submit_refused_by_our_key_is_provider_unavailable():
    with _client(lambda r: httpx.Response(401, json={"detail": "no"})) as client:
        with pytest.raises(generate.VideoFailure) as caught:
            fal.submit(upscale.FAL_ENDPOINT, {}, client=client)
    assert caught.value.code == fal.PROVIDER_UNAVAILABLE


def test_no_key_is_provider_unavailable(monkeypatch):
    monkeypatch.setattr(ai_access.settings, "fal_key", None, raising=False)
    with pytest.raises(generate.VideoFailure) as caught:
        fal.submit(upscale.FAL_ENDPOINT, {})
    assert caught.value.code == fal.PROVIDER_UNAVAILABLE


def test_status_in_queue_then_completed_with_its_cost():
    answers = {
        "/fal-ai/bytedance-upscaler/requests/req-1/status": {"status": "IN_QUEUE"},
    }

    def queued(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=answers[request.url.path])

    with _client(queued) as client:
        assert fal.status(upscale.FAL_ENDPOINT, "req-1", Decimal("0.0072"), client=client).status == fal.PENDING

    def done(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/status"):
            return httpx.Response(200, json={"status": "COMPLETED"})
        return httpx.Response(200, json={"video": {"url": "https://v3b.fal.media/files/out.mp4"}, "duration": 4.04})

    with _client(done) as client:
        job = fal.status(upscale.FAL_ENDPOINT, "req-1", Decimal("0.072"), client=client)
    assert job.status == fal.COMPLETED
    assert job.content_url == "https://v3b.fal.media/files/out.mp4"
    assert job.cost == Decimal("0.290880")


def test_a_result_off_fal_s_cdn_is_a_failure():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/status"):
            return httpx.Response(200, json={"status": "COMPLETED"})
        return httpx.Response(200, json={"video": {"url": "https://evil.example/out.mp4"}, "duration": 4})

    with _client(handler) as client:
        job = fal.status(upscale.FAL_ENDPOINT, "req-1", Decimal("0.0072"), client=client)
    assert job.status == fal.FAILED and job.content_url is None


def test_a_result_fal_refuses_is_a_failure_now_not_read_again():
    """12-10: fal answered the result of a completed Kling request with a 422 (non-square pixels); read as
    unreadable, the poll asked again for ~9 min until its deadline."""
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/status"):
            return httpx.Response(200, json={"status": "COMPLETED"})
        return httpx.Response(422, json={"detail": [{"msg": "Video has non-square pixels."}]})

    with _client(handler) as client:
        job = fal.status(upscale.FAL_ENDPOINT, "req-1", Decimal("0.0072"), client=client)
    assert job.failure == "request_rejected" and job.content_url is None

    def busy(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/status"):
            return httpx.Response(200, json={"status": "COMPLETED"})
        return httpx.Response(503)

    with _client(busy) as client, pytest.raises(generate.VideoFailure):  # a 5xx is still read again
        fal.status(upscale.FAL_ENDPOINT, "req-1", Decimal("0.0072"), client=client)


def test_download_takes_only_fal_s_cdn(tmp_path):
    with pytest.raises(generate.VideoFailure):
        fal.download("https://evil.example/out.mp4", str(tmp_path / "x.mp4"))
    with _client(lambda r: httpx.Response(200, content=b"mp4bytes")) as client:
        assert fal.download("https://v3b.fal.media/files/out.mp4", str(tmp_path / "y.mp4"), client=client) == 8


# --------------------------------------------------------------------------- the chat agent's gate


def test_agent_upscale_needs_a_chat_video_and_nothing_else(monkeypatch):
    from app.agents.graph.agent_v2 import video_adapters
    from app.agents.graph.agent_v2.actions import VideoAction
    from app.agents.graph.agent_v2.video_upscale_adapters import check

    monkeypatch.setattr(video_adapters, "_video_entry", lambda state, n: {"id": "a", "n": 2} if n == 2 else None)
    ok = VideoAction(kind="video", quote="", from_video=2, upscale="flux")
    assert check({}, 1, ok) == []
    missing = VideoAction(kind="video", quote="", from_video=5, upscale="flux")
    assert [e["code"] for e in check({}, 1, missing)] == ["no_such_upscale_video"]
    extra = VideoAction(kind="video", quote="", from_video=2, upscale="bytedance_standard", prompt="make it pop")
    assert [e["code"] for e in check({}, 1, extra)] == ["upscale_with_settings"]


def test_the_pill_s_upscaler_stands_where_the_words_name_none():
    from app.agents.graph.agent_v2.actions import VideoAction
    from app.agents.graph.agent_v2.video_upscale_adapters import asked_upscaler
    from app.agents.shared.constants import TURN_VIDEO_DEFAULTS_KEY

    auto = VideoAction(kind="video", quote="upscale it", from_video=1, upscale="auto")
    named = VideoAction(kind="video", quote="with flux", from_video=1, upscale="flux")
    picked = {TURN_VIDEO_DEFAULTS_KEY: {"model": None, "upscaler": "bytedance_standard"}}
    assert asked_upscaler(picked, auto) == "bytedance_standard"
    assert asked_upscaler(picked, named) == "flux"
    assert asked_upscaler({TURN_VIDEO_DEFAULTS_KEY: None}, auto) is None


# --------------------------------------------------------------------------- a long video in the chat


def _long_turn(monkeypatch, seconds=32.0, parts=2, refusal=None):
    """One upscale action on Video 2: ``(state, run)`` — the prices, the start and the reply's language stubbed."""
    import asyncio
    from types import SimpleNamespace
    from uuid import uuid4

    from app.agents.graph import reply_language
    from app.agents.graph.agent_v2 import video_adapters, video_upscale_adapters
    from app.agents.graph.agent_v2.actions import VideoAction

    state, started, clip = {"_user_id": str(uuid4())}, [], str(uuid4())
    monkeypatch.setattr("app.database.SessionLocal", lambda: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(upscale, "options", lambda db, user_id, item: {
        "video": {"seconds": seconds, "width": 480, "height": 854},
        "upscalers": [{"key": u.key, "price_credits": 35, "refusal": refusal, "part_seconds": u.part_seconds,
                       "parts": parts, "expected_seconds": 490} for u in UPSCALERS.values()]})
    monkeypatch.setattr(video_adapters, "_video_entry", lambda state, n: {"id": clip, "n": 2})
    monkeypatch.setattr(video_adapters, "_key", lambda state: uuid4())

    async def start(state, card, refused):
        started.append(card["offer_id"])
        card["video"]["generation"] = {"status": "queued"}
        return True, None

    async def same(state, text):
        return text

    monkeypatch.setattr(video_adapters, "_start", start)
    monkeypatch.setattr(reply_language, "localize_reply", same)

    def run(key="auto"):
        async def go():
            action = VideoAction(kind="video", quote="", from_video=2, upscale=key)
            return [r async for r in video_upscale_adapters.run_upscale(SimpleNamespace(state=state), action, {})][0]
        return asyncio.run(go())

    return state, started, run


def _cards(state):
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY

    return [c for e in state.get(ACTION_CARDS_LOG_KEY) or [] for c in e["cards"]]


def test_a_long_video_is_offered_in_parts_and_the_yes_starts_that_offer(monkeypatch):
    state, started, run = _long_turn(monkeypatch)
    asked = run()
    assert asked.ok and not started and "2 parts" in asked.text and "35 credits" in asked.text and asked.text.endswith("?")
    offer = _cards(state)[0]
    assert not offer["video"].get("generation")
    assert run().ok
    # One card and one offer: its button and the yes pay for one video.
    assert started == [offer["offer_id"]] and [c["offer_id"] for c in _cards(state)] == [offer["offer_id"]]
    assert _cards(state)[0]["video"]["generation"]


def test_another_upscaler_is_a_new_price_and_a_new_question(monkeypatch):
    state, started, run = _long_turn(monkeypatch)
    run("bytedance_standard")
    assert run("flux").text.endswith("?") and not started and len(_cards(state)) == 2


def test_a_short_video_starts_at_the_first_ask(monkeypatch):
    state, started, run = _long_turn(monkeypatch, seconds=12.0, parts=1)
    assert run().ok and len(started) == 1
