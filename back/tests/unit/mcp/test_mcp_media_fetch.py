"""``mcp/media_fetch.py`` — the most attackable surface in the MCP catalog.

An agent names a URL and the backend downloads it from inside the Docker
network with a service account's reach. Every case here is a refusal that
would be invisible if it broke: the bytes decide the type (not the header, not
the URL extension) and choose the cap only after the sniff, a video streams
to a temp file and never through the buffering walk, a declaration over every
cap never reaches the body, a web page is refused from its headers before its
body is paid for, a decompression bomb is *too large* rather than "not an
image", and a private target is refused whether it arrives as an IP literal or
as a name that resolves private.

Split out of ``test_mcp_media.py`` on the seam its own docstring already named
— the fetch unit vs. the attach tool — when the two halves together passed the
500-line cap. The guard's own knobs (per-hop veto,
pre-body ``response_check``, total ``deadline_s``, redirect budget) belong to
``url_safety`` and are tested in ``tests/unit/utils/test_url_safety_hop_check``.

No network: the guarded client's transport is a ``MockTransport``.
"""

from __future__ import annotations

import hashlib
import io

import httpx
import pytest

from app.utils import url_safety

IMAGE_URL = "https://cdn.example.com/photo.jpg"
_PUBLIC_IP = "93.184.216.34"
_MB = 1024 * 1024
#: What the MCP path passes today: X's 512 MB (the plan cap is 1 GB).
VIDEO_CAP = 512 * _MB


def _movie(size: int, brand: bytes = b"mp42") -> bytes:
    """An ISO-BMFF header the sniff accepts, padded to ``size`` bytes."""
    head = b"\x00\x00\x00\x18ftyp" + brand + b"\x00\x00\x00\x00" + brand + b"isom"
    return head + b"\x00" * (size - len(head))


def _encoded(fmt: str, size=(8, 8)) -> bytes:
    """Real encoded image bytes — the sniff and Pillow both have to accept them."""
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", size, (10, 20, 30)).save(buffer, fmt)
    return buffer.getvalue()


# --------------------------------------------------------------------------- #
# The fetch
# --------------------------------------------------------------------------- #
@pytest.fixture()
def public_dns(monkeypatch):
    monkeypatch.setattr(url_safety, "_resolve", lambda hostname: [_PUBLIC_IP])


def _serve(
    monkeypatch, body: bytes, *, content_type: str, declared=None, code=200
) -> list:
    """Point the guarded client at a mock transport instead of the network.

    Returns a list that gains an entry when the body is actually iterated, so a
    refusal that is supposed to be free can be proved to be free.
    """
    read: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        headers = {"content-type": content_type}
        if declared is not None:
            headers["content-length"] = str(declared)

        def stream():
            read.append(1)
            yield body

        return httpx.Response(code, headers=headers, content=stream())

    monkeypatch.setattr(
        "app.mcp.media_fetch.pinned_transport_sync",
        lambda pin: httpx.MockTransport(handler),
    )
    return read


def _fetch_fails(url: str = IMAGE_URL) -> dict:
    """The error body ``fetch_media`` refused with."""
    from app.mcp.errors import McpFailure, error_body
    from app.mcp.media_fetch import fetch_media

    with pytest.raises(McpFailure) as raised:
        fetch_media(url, video_max_bytes=VIDEO_CAP)
    return error_body(raised.value)


def test_the_bytes_decide_the_type_not_the_header_or_the_url(monkeypatch, public_dns):
    """A `.jpg` URL served as `image/jpeg` that is really a PNG is a PNG."""
    from app.mcp.media_fetch import fetch_media

    _serve(monkeypatch, _encoded("PNG"), content_type="image/jpeg")
    fetched = fetch_media(IMAGE_URL, video_max_bytes=VIDEO_CAP)
    assert (fetched.mime, fetched.ext) == ("image/png", "png")
    assert (fetched.width, fetched.height, fetched.size) == (8, 8, len(fetched.data))


def test_an_oversized_image_declaration_is_refused_as_an_image(monkeypatch, public_dns):
    """The cap is chosen by the sniff, so the refusal names what the bytes are."""
    from app.services.media import MAX_IMAGE_SIZE

    _serve(
        monkeypatch, _encoded("PNG"), content_type="image/png", declared=MAX_IMAGE_SIZE + 1
    )
    body = _fetch_fails()
    assert body["code"] == "too_large" and "image" in body["message"]


def test_a_declaration_over_every_cap_never_reaches_the_body(monkeypatch, public_dns):
    read = _serve(
        monkeypatch, _movie(64), content_type="video/mp4", declared=VIDEO_CAP + 1
    )
    body = _fetch_fails()
    assert body["code"] == "too_large" and "512 MB" in body["message"]
    assert read == []


def test_a_video_past_the_image_cap_streams_to_a_temp_file(monkeypatch, public_dns):
    """Live 2026-09-13: a 16 MB MP4 was refused as "an image larger than 8 MB"
    because the image cap ran before the sniff. Now the bytes pick the cap, and
    the body never passes through the buffering walk."""
    from app.mcp.media_bodies import FetchedVideo
    from app.mcp.media_fetch import fetch_media
    from app.services.media import MAX_IMAGE_SIZE

    def buffered(*args, **kwargs):
        raise AssertionError("the in-memory fetcher was used for a video")

    monkeypatch.setattr("app.utils.url_safety.fetchers._store_body", buffered)
    movie = _movie(MAX_IMAGE_SIZE + _MB)
    _serve(monkeypatch, movie, content_type="video/mp4", declared=len(movie))

    video = fetch_media(IMAGE_URL, video_max_bytes=VIDEO_CAP)
    try:
        assert isinstance(video, FetchedVideo)
        assert (video.mime, video.ext, video.size) == ("video/mp4", "mp4", len(movie))
        assert video.sha256 == hashlib.sha256(movie).hexdigest()
        assert video.file.read() == movie
    finally:
        video.close()
    assert video.file.closed


def test_a_quicktime_movie_is_stored_as_mov(monkeypatch, public_dns):
    from app.mcp.media_fetch import fetch_media

    _serve(monkeypatch, _movie(128, brand=b"qt  "), content_type="application/octet-stream")
    video = fetch_media(IMAGE_URL, video_max_bytes=VIDEO_CAP)
    video.close()
    assert (video.mime, video.ext) == ("video/quicktime", "mov")


def test_a_video_over_the_cap_is_refused_as_a_video(monkeypatch, public_dns):
    """No ``Content-Length``: the cap is enforced while streaming."""
    _serve(monkeypatch, _movie(2 * _MB), content_type="video/mp4")
    from app.mcp.errors import McpFailure
    from app.mcp.media_bodies import MediaTooLarge
    from app.mcp.media_fetch import fetch_media

    with pytest.raises(McpFailure) as raised:
        fetch_media(IMAGE_URL, video_max_bytes=_MB)
    assert isinstance(raised.value, MediaTooLarge) and raised.value.seen > _MB
    assert raised.value.code == "too_large"
    assert raised.value.message == "That video is larger than 1 MB."


def test_a_heic_photo_is_not_a_video(monkeypatch, public_dns):
    """An ``ftyp`` box alone is not a video: HEIC/AVIF photos carry one too."""
    _serve(monkeypatch, _movie(128, brand=b"heic"), content_type="image/heic")
    assert _fetch_fails()["code"] == "not_an_image"


def test_a_web_page_is_refused_from_its_headers(monkeypatch, public_dns):
    """Not after the download: the guard buffers the whole capped body inside
    its stream context, so the check has to run as its ``response_check``."""
    read = _serve(monkeypatch, b"<html>nope</html>", content_type="text/html")
    assert _fetch_fails()["code"] == "unsupported_media_type"
    assert read == []


def test_an_mp3_served_as_text_plain_is_audio_the_bytes_decide(monkeypatch, public_dns):
    """Google Cloud Storage served ElevenLabs' voice preview MP3 ("ID3…") as
    ``text/plain``; the header refusal called it "a web page, not an image file". The sniff decides now."""
    from app.mcp.media_bodies import FetchedAudio
    from app.mcp.media_fetch import fetch_media
    from tests.unit.services.test_media_audio import mp3_bytes

    data = mp3_bytes(frames=40)
    for header in ("text/plain", "text/plain; charset=utf-8", "binary/octet-stream", "application/octet-stream"):
        _serve(monkeypatch, data, content_type=header)
        audio = fetch_media(IMAGE_URL, video_max_bytes=VIDEO_CAP, audio_max_bytes=_MB)
        try:
            assert isinstance(audio, FetchedAudio) and audio.mime == "audio/mpeg"
        finally:
            audio.close()


def test_text_plain_html_bytes_are_a_web_page_and_other_bytes_no_file_we_take(monkeypatch, public_dns):
    """The bytes say which refusal: HTML reads as a web page; anything else names what the caller takes."""
    from app.mcp.errors import McpFailure, error_body
    from app.mcp.media_fetch import fetch_media

    _serve(monkeypatch, b"\xef\xbb\xbf\n  <!DOCTYPE html><html>hi</html>", content_type="text/plain")
    body = _fetch_fails()
    assert body["code"] == "unsupported_media_type" and "web page" in body["message"]
    assert "image or video file" in body["message"]  # a caller that takes no audio
    with pytest.raises(McpFailure) as raised:
        fetch_media(IMAGE_URL, video_max_bytes=VIDEO_CAP, audio_max_bytes=_MB)
    assert "media file (image, video or audio)" in error_body(raised.value)["message"]
    assert "image file" not in error_body(raised.value)["message"]
    _serve(monkeypatch, b"just some words, not a file", content_type="text/plain")
    body = _fetch_fails()
    assert body["code"] == "not_an_image" and "web page" not in body["message"] and "audio" not in body["message"]


def test_a_page_or_document_header_is_still_refused_before_the_body(monkeypatch, public_dns):
    for header in ("text/html; charset=utf-8", "application/xhtml+xml", "application/pdf"):
        read = _serve(monkeypatch, b"%PDF or <html>", content_type=header)
        assert _fetch_fails()["code"] == "unsupported_media_type" and read == []


def test_an_html_error_page_is_unreachable_not_unsupported(monkeypatch, public_dns):
    """The pre-body check steps aside for a non-2xx: the link is fine, the
    server said no, and ``unreachable_url`` is the code that says so."""
    _serve(monkeypatch, b"<html>404</html>", content_type="text/html", code=404)
    assert _fetch_fails()["code"] == "unreachable_url"


def test_a_decompression_bomb_is_too_large_not_unreadable(monkeypatch, public_dns):
    """Pillow refuses past 2x MAX_IMAGE_PIXELS from inside ``open``; without
    its own except clause that lands in the blanket one as ``not_an_image``,
    which sends an agent looking for a corrupt file instead of a smaller one."""
    from PIL import Image

    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)  # an 8x8 PNG is 64 px
    _serve(monkeypatch, _encoded("PNG"), content_type="image/png")
    assert _fetch_fails()["code"] == "too_large"


def test_a_read_timeout_is_an_unreachable_url(monkeypatch, public_dns):
    """Where the total deadline lands: ``_check_deadline`` raises
    ``httpx.ReadTimeout`` and this is the mapping that gives the agent a code
    it can act on."""

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("too slow")

    monkeypatch.setattr(
        "app.mcp.media_fetch.pinned_transport_sync",
        lambda pin: httpx.MockTransport(handler),
    )
    assert _fetch_fails()["code"] == "unreachable_url"


def test_an_ip_literal_is_refused(monkeypatch, public_dns):
    _serve(monkeypatch, _encoded("PNG"), content_type="image/png")
    assert _fetch_fails("https://10.0.0.5/x.png")["code"] == "private_address"
    assert _fetch_fails(f"https://{_PUBLIC_IP}/x.png")["code"] == "private_address"


def test_a_name_that_resolves_private_is_refused(monkeypatch):
    monkeypatch.setattr(url_safety, "_resolve", lambda hostname: ["169.254.169.254"])
    _serve(monkeypatch, _encoded("PNG"), content_type="image/png")
    assert _fetch_fails()["code"] == "private_address"


def test_bytes_that_are_not_an_image_are_refused(monkeypatch, public_dns):
    _serve(monkeypatch, b"MZ\x90\x00 definitely not", content_type="image/png")
    assert _fetch_fails()["code"] == "not_an_image"


@pytest.mark.parametrize("status,encoding", [
    *((200, encoding) for encoding in ("gzip", "deflate", "br", "zstd", "identity, gzip", "unknown", "")),
    (302, "gzip"), (404, "gzip"), (500, "gzip"),
])
def test_http_encoded_response_never_reaches_body_or_decoder(monkeypatch, public_dns, status, encoding):
    """Even a tiny compressed bomb must be rejected before decoder allocation."""
    import gzip

    encoded = gzip.compress(b"A" * (1024 * 1024))
    assert len(encoded) < 2048
    requests = []
    reads = []

    def body():
        reads.append(True)
        yield encoded

    def handler(request):
        requests.append(request)
        assert request.headers["accept-encoding"] == "identity"
        return httpx.Response(status, headers={
            "content-encoding": encoding, "content-type": "image/png",
            "content-length": str(len(encoded)), "location": "/next",
        }, content=body())

    def decoder_forbidden(self):
        raise AssertionError("HTTPX decoder was reached before encoding rejection")

    monkeypatch.setattr(httpx.Response, "_get_content_decoder", decoder_forbidden)
    monkeypatch.setattr("app.mcp.media_fetch.pinned_transport_sync", lambda pin: httpx.MockTransport(handler))
    assert _fetch_fails()["code"] == "unreachable_url"
    assert reads == []
    assert len(requests) == 1


def test_http_encoding_is_rejected_after_an_unencoded_redirect(monkeypatch, public_dns):
    requests = []
    reads = []
    original_decoder = httpx.Response._get_content_decoder

    def guarded_decoder(response):
        assert not response.headers.get("content-encoding")
        return original_decoder(response)

    def body():
        reads.append(True)
        yield b"should never be read"

    def handler(request):
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(302, headers={"location": "/next"})
        return httpx.Response(200, headers={"content-encoding": "gzip", "content-type": "image/png"}, content=body())

    monkeypatch.setattr(httpx.Response, "_get_content_decoder", guarded_decoder)
    monkeypatch.setattr("app.mcp.media_fetch.pinned_transport_sync", lambda pin: httpx.MockTransport(handler))
    assert _fetch_fails()["code"] == "unreachable_url"
    assert reads == []
    assert len(requests) == 2


def test_explicit_identity_image_still_downloads(monkeypatch, public_dns):
    from app.mcp.media_fetch import fetch_media

    def handler(request):
        assert request.headers["accept-encoding"] == "identity"
        return httpx.Response(200, headers={"content-encoding": "identity"}, content=_encoded("PNG"))

    monkeypatch.setattr("app.mcp.media_fetch.pinned_transport_sync", lambda pin: httpx.MockTransport(handler))
    image = fetch_media(IMAGE_URL, video_max_bytes=VIDEO_CAP)
    assert (image.mime, image.width, image.height) == ("image/png", 8, 8)
