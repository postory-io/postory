"""The OpenRouter video API client with its HTTP stubbed
(``httpx.MockTransport``): the request body per model, submit / status / download, each
failure code read from a structured field (and Seedance's fixed real-person sentence), the
download's cap and origin. No network, no model."""

from __future__ import annotations

import json
from decimal import Decimal

import httpx
import pytest

from app.config import settings
from app.services.videos import generate
from app.services.videos.generate import JobStatus, VideoFailure, download, request_body, status, submit
from app.services.videos.models import VIDEO_MODELS

SEEDANCE = VIDEO_MODELS["bytedance/seedance-2.6"]
GROK = VIDEO_MODELS["x-ai/grok-imagine-video-1.5-lite"]
BASE = "https://openrouter.test/api/v1"
FRAME = "data:image/jpeg;base64,AAAA"


@pytest.fixture(autouse=True)
def keyed(monkeypatch):
    monkeypatch.setattr(settings, "openrouter_api_key", "sk-test")
    monkeypatch.setattr(settings, "openrouter_base_url", BASE + "/")


def client_for(handler, seen: list | None = None) -> httpx.Client:
    def wrapped(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return handler(request)

    return httpx.Client(transport=httpx.MockTransport(wrapped))


def test_request_body_seedance():
    body = request_body(SEEDANCE, prompt="A cup steams", aspect="9:16", seconds=5, resolution="720p", sound=True,
                        frames=[("first_frame", FRAME), ("last_frame", FRAME + "B")])
    assert body == {
        "model": "bytedance/seedance-2.6", "prompt": "A cup steams", "duration": 5,
        "resolution": "720p", "aspect_ratio": "9:16", "generate_audio": True,
        "frame_images": [
            {"type": "image_url", "image_url": {"url": FRAME}, "frame_type": "first_frame"},
            {"type": "image_url", "image_url": {"url": FRAME + "B"}, "frame_type": "last_frame"},
        ],
        "provider": {"options": {"seed": {"watermark": False}, "byteplus": {"watermark": False}}},
    }
    # The body is a copy: the model's options stay as they are.
    body["provider"]["options"]["seed"]["watermark"] = True
    assert SEEDANCE.provider_options["seed"]["watermark"] is False


def test_request_body_grok_text_only():
    body = request_body(GROK, prompt="p", aspect="1:1", seconds=1, resolution="480p", sound=False, frames=[])
    assert body == {"model": GROK.id, "prompt": "p", "duration": 1, "resolution": "480p", "aspect_ratio": "1:1",
                    "generate_audio": False}


def test_submit_posts_the_body_with_the_key():
    seen: list = []
    client = client_for(lambda r: httpx.Response(202, json={"id": "job1", "status": "pending",
                                                            "polling_url": f"{BASE}/videos/job1"}), seen)
    body = {"model": GROK.id, "prompt": "p"}
    assert submit(body, client=client) == "job1"
    req = seen[0]
    assert req.method == "POST" and str(req.url) == f"{BASE}/videos"
    assert req.headers["Authorization"] == "Bearer sk-test" and req.headers["X-Title"] == "Postory"
    assert json.loads(req.content) == body


def test_no_key_is_provider_unavailable(monkeypatch):
    monkeypatch.setattr(settings, "openrouter_api_key", None)
    with pytest.raises(VideoFailure) as err:
        submit({}, client=client_for(lambda r: httpx.Response(202, json={"id": "x"})))
    assert err.value.code == "provider_unavailable"


#: Seedance's words on a holiday clip whose sound it judged copyrighted (a real job).
_COPYRIGHT = ("The request failed because the output audio may be related to copyright restrictions. "
              "Request id: 02170000000000100000000000000000000ffff0a00000100000a")
#: The same refusal on the picture (a real job).
_COPYRIGHT_VIDEO = ("The request failed because the output video may be related to copyright restrictions. "
                    "Request id: 02170000000000200000000000000000000ffff0a00000200000b")
#: Seedance's words on a finished clip its own check held back: a plant shop's invitation (a real job).
_FLAGGED = ("The request failed because the output audio may contain sensitive information. "
            "Request id: 02170000000000300000000000000000000ffff0a00000300000c")


def _error(status: int, message: str = "nope", **metadata) -> httpx.Response:
    error: dict = {"code": status, "message": message}
    if metadata:
        error["metadata"] = metadata
    return httpx.Response(status, json={"error": error})


@pytest.mark.parametrize("response, code", [
    (_error(401), "provider_unavailable"),
    (_error(402), "provider_unavailable"),
    (_error(403, "Key limit exceeded", scope="key_limit"), "provider_unavailable"),
    (_error(403, "flagged: violence."), "refused_by_provider"),
    (_error(408), "timeout"),
    (_error(504), "timeout"),
    (_error(400, "The image may contain real person. To use a face, generate it with "
                 "bytedance-seed/seedream-5-5 ... within 30 days"), "real_person_refused"),
    (_error(400, "Provider returned error", provider_error_code="InputImageSensitiveContentDetected"),
     "refused_by_provider"),
    (_error(400, "duration must be one of 4, 6, 8"), "request_rejected"),
    (_error(400, _COPYRIGHT), "refused_by_provider"),
    (_error(422, _COPYRIGHT), "refused_by_provider"),
    (_error(400, _COPYRIGHT_VIDEO), "refused_by_provider"),
    (_error(404), "request_rejected"),
    (_error(429), "provider_error"),
    (_error(500), "provider_error"),
    (_error(503), "provider_error"),
    (httpx.Response(502, content=b"<html>bad gateway</html>"), "provider_error"),
    (httpx.Response(202, json={"status": "pending"}), "provider_error"),  # no job id
    (httpx.Response(200, json={"error": {"code": 402, "message": "x"}}), "provider_unavailable"),
    (httpx.Response(202, content=b"not json"), "provider_error"),
])
def test_submit_error_mapping(response, code):
    with pytest.raises(VideoFailure) as err:
        submit({}, client=client_for(lambda r: response))
    assert err.value.code == code


def test_a_copyright_sentence_on_a_5xx_is_not_matched():
    with pytest.raises(VideoFailure) as err:
        submit({}, client=client_for(lambda r: _error(500, _COPYRIGHT)))
    assert err.value.code == "provider_error"


def test_a_real_person_sentence_outside_a_400_is_not_matched():
    with pytest.raises(VideoFailure) as err:
        submit({}, client=client_for(lambda r: _error(500, "may contain real person")))
    assert err.value.code == "provider_error"


def test_a_submit_waits_longer_than_a_status_read():
    """Chat: OpenRouter answers a submit once it has fetched the photos and voice sample;
    a Seedance part went past 60 s and closed as a never-retried timeout, so the submit reads for 150 s."""
    from app.services.videos import generate

    seen = {}

    def ok(request):
        seen["read"] = request.extensions["timeout"]["read"]
        return httpx.Response(200, json={"id": "job-1"})

    assert submit({}, client=client_for(ok)) == "job-1"
    assert seen["read"] == generate.SUBMIT_TIMEOUT_S == 150.0 > generate.TIMEOUT_S


def test_network_and_timeout():
    def slow(request):
        raise httpx.ReadTimeout("slow", request=request)

    def down(request):
        raise httpx.ConnectError("down", request=request)

    with pytest.raises(VideoFailure) as err:
        submit({}, client=client_for(slow))
    assert err.value.code == "timeout"
    with pytest.raises(VideoFailure) as err:
        submit({}, client=client_for(down))
    assert err.value.code == "provider_error"


def test_status_pending_and_completed():
    seen: list = []
    answers = iter([
        httpx.Response(200, json={"id": "j/1", "status": "in_progress"}),
        httpx.Response(200, json={"id": "j/1", "status": "completed", "usage": {"cost": 0.0412, "is_byok": False},
                                  "unsigned_urls": [f"{BASE}/videos/j%2F1/content?index=0"]}),
    ])
    client = client_for(lambda r: next(answers), seen)
    first = status("j/1", client=client)
    assert first == JobStatus(status="in_progress", error=None, cost=None, content_url=None)
    assert not first.terminal and first.failure is None
    done = status("j/1", client=client)
    assert done.status == "completed" and done.cost == Decimal("0.0412") and done.terminal
    assert done.content_url == f"{BASE}/videos/j%2F1/content?index=0" and done.failure is None
    assert str(seen[0].url) == f"{BASE}/videos/j%2F1" and seen[0].method == "GET"


@pytest.mark.parametrize("state, error, failure", [
    ("failed", "Generated video rejected by content moderation.", "provider_failed"),
    ("failed", None, "provider_failed"),
    ("cancelled", "Job was cancelled", "provider_failed"),
    ("expired", "Job exceeded maximum time to live", "provider_failed"),
    ("failed", "Input image may contain real person.", "real_person_refused"),
    ("failed", _COPYRIGHT, "refused_by_provider"),
    ("failed", _COPYRIGHT_VIDEO, "refused_by_provider"),
    ("failed", _FLAGGED, "output_flagged"),
    ("failed", _FLAGGED.replace("audio", "video"), "output_flagged"),
])
def test_status_terminal_failures(state, error, failure):
    payload = {"id": "j", "status": state}
    if error:
        payload["error"] = error
    job = status("j", client=client_for(lambda r: httpx.Response(200, json=payload)))
    assert job.terminal and job.failure == failure and job.error == error and job.cost is None


def test_status_errors():
    for response, code in [
        (_error(404), "request_rejected"),
        (_error(401), "provider_unavailable"),
        (_error(503), "provider_error"),
        (httpx.Response(200, json={"id": "j", "status": "weird"}), "provider_error"),
    ]:
        with pytest.raises(VideoFailure) as err:
            status("j", client=client_for(lambda r, resp=response: resp))
        assert err.value.code == code


def test_status_bad_cost_is_none():
    job = status("j", client=client_for(lambda r: httpx.Response(
        200, json={"id": "j", "status": "completed", "usage": {"cost": "lots"}})))
    assert job.cost is None


def test_download_streams_into_the_file_with_the_key(tmp_path):
    seen: list = []
    data = b"\x00\x00\x00\x18ftypmp42" + b"x" * 5000
    dest = tmp_path / "v.mp4"
    n = download("job1", str(dest), client=client_for(lambda r: httpx.Response(200, content=data), seen))
    assert n == len(data) and dest.read_bytes() == data
    assert str(seen[0].url) == f"{BASE}/videos/job1/content?index=0"
    assert seen[0].headers["Authorization"] == "Bearer sk-test"


def test_download_uses_the_returned_url_only_on_our_origin(tmp_path):
    seen: list = []
    client = client_for(lambda r: httpx.Response(200, content=b"video"), seen)
    download("job1", str(tmp_path / "a.mp4"), url=f"{BASE}/videos/job1/content?index=0&r=eu", client=client)
    download("job1", str(tmp_path / "b.mp4"), url="https://evil.example/videos/job1/content", client=client)
    assert str(seen[0].url) == f"{BASE}/videos/job1/content?index=0&r=eu"
    assert str(seen[1].url) == f"{BASE}/videos/job1/content?index=0"  # the key never leaves OpenRouter


def test_download_cap_removes_the_partial_file(tmp_path):
    dest = tmp_path / "v.mp4"

    def chunks(request):
        return httpx.Response(200, content=iter([b"a" * 600, b"b" * 600]))

    with pytest.raises(VideoFailure) as err:
        download("job1", str(dest), max_bytes=1000, client=client_for(chunks))
    assert err.value.code == "video_too_large" and not dest.exists()
    # A declared length over the cap stops before writing.
    with pytest.raises(VideoFailure) as err:
        download("job1", str(dest), max_bytes=1000, client=client_for(
            lambda r: httpx.Response(200, content=b"a" * 2000)))
    assert err.value.code == "video_too_large" and not dest.exists()
    assert generate.MAX_VIDEO_BYTES == 300 * 1024 * 1024


def test_download_errors_leave_no_file_and_keep_others(tmp_path):
    keep = tmp_path / "keep.mp4"
    keep.write_bytes(b"old")
    with pytest.raises(VideoFailure) as err:
        download("job1", str(keep), client=client_for(lambda r: _error(404, "Job is not completed")))
    assert err.value.code == "request_rejected" and keep.read_bytes() == b"old"  # never opened
    dest = tmp_path / "v.mp4"
    with pytest.raises(VideoFailure) as err:
        download("job1", str(dest), client=client_for(lambda r: httpx.Response(200, content=b"")))
    assert err.value.code == "provider_error" and not dest.exists()

    def cut(request):
        def body():
            yield b"partial"
            raise httpx.ReadTimeout("cut", request=request)
        return httpx.Response(200, content=body())

    with pytest.raises(VideoFailure) as err:
        download("job1", str(dest), client=client_for(cut))
    assert err.value.code == "timeout" and not dest.exists()


def test_download_whole_fetch_deadline(tmp_path, monkeypatch):
    monkeypatch.setattr(generate, "DOWNLOAD_DEADLINE_S", -1.0)
    dest = tmp_path / "v.mp4"
    with pytest.raises(VideoFailure) as err:
        download("job1", str(dest), client=client_for(lambda r: httpx.Response(200, content=b"video")))
    assert err.value.code == "timeout" and not dest.exists()


def test_request_body_extend_asks_an_adaptive_ratio_and_no_aspect():
    """(real call 12-09): an extend of reference video 1 fails unless BytePlus's ratio is adaptive and no
    aspect_ratio is sent; the model's options stay as they are; an extend with no reference is a bug."""
    body = request_body(SEEDANCE, prompt="Extend reference video 1 forward", aspect="9:16", seconds=5,
                        resolution="480p", sound=True, references=["https://media/clip.mp4"], extend=True)
    assert "aspect_ratio" not in body and body["provider"]["options"]["byteplus"] == {"watermark": False,
                                                                                      "ratio": "adaptive"}
    assert "ratio" not in SEEDANCE.provider_options["byteplus"]
    with pytest.raises(ValueError):
        request_body(SEEDANCE, prompt="x", aspect="9:16", seconds=5, resolution="480p", sound=True, extend=True)


def test_request_body_happywan_extends_by_its_task():
    """OpenRouter's ``task: extend`` (its docs): the clip as the one reference video, no aspect, no options."""
    happywan = VIDEO_MODELS["alibaba/happywan"]
    body = request_body(happywan, prompt="x", aspect="9:16", seconds=5, resolution="480p", sound=True,
                        references=["https://media/clip.mp4"], extend=True)
    assert body["task"] == "extend" and "aspect_ratio" not in body and "provider" not in body
    assert "task" not in request_body(happywan, prompt="x", aspect="9:16", seconds=5, resolution="480p", sound=True)
    # "extend only supports reference_video" (real call 12-13): with a voice or a photo it is a reference request
    for more in ({"audios": ["https://media/v.mp3"]}, {"photos": ["data:image/png;base64,x"]}):
        body = request_body(happywan, prompt="x", aspect="9:16", seconds=5, resolution="480p", sound=True,
                            references=["https://media/clip.mp4"], extend=True, **more)
        assert "task" not in body and body["aspect_ratio"] == "9:16" and len(body["input_references"]) == 2


def test_alibabas_content_check_is_a_refusal_not_a_bad_request():
    for code in ("DataInspectionFailed", "IPInfringementSuspect"):
        assert generate.failure_for(400, {"code": 400, "metadata": {"provider_error_code": code}}) == \
            "refused_by_provider"
