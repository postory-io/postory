"""Save frame's decoder (services/video_frames.py): the frame a player shows at a moment, upright, as a PNG."""

from __future__ import annotations

import io

import pytest
from PIL import Image

from app.services import video_frames

FPS = 10
#: One colour per second: frames 0-9 red, 10-19 green, 20-29 blue.
COLOURS = [(255, 0, 0), (0, 255, 0), (0, 0, 255)]


def _clip(tmp_path) -> str:
    import av
    import numpy as np

    path = tmp_path / "clip.mp4"
    with av.open(str(path), "w") as out:
        stream = out.add_stream("libx264", rate=FPS)
        stream.width, stream.height, stream.pix_fmt = 64, 32, "yuv420p"
        stream.options = {"g": "15"}  # a keyframe every 1.5 s: a seek lands before the moment and decodes forward
        for colour in COLOURS:
            for _ in range(FPS):
                picture = np.zeros((32, 64, 3), dtype=np.uint8)
                picture[:, :] = colour
                for packet in stream.encode(av.VideoFrame.from_ndarray(picture, format="rgb24")):
                    out.mux(packet)
        for packet in stream.encode():
            out.mux(packet)
    return str(path)


def _colour(frame: video_frames.Frame) -> tuple[int, int, int]:
    image = Image.open(io.BytesIO(frame.data)).convert("RGB")
    return image.getpixel((image.width // 2, image.height // 2))


def _close(actual, expected, slack: int = 40) -> bool:
    return all(abs(a - e) <= slack for a, e in zip(actual, expected))


@pytest.mark.parametrize("at, colour, taken", [
    (0.0, COLOURS[0], 0.0),
    (1.55, COLOURS[1], 1.5),   # between frames: the one on screen (1.5), never the next
    (1.6, COLOURS[1], 1.6),
    (2.95, COLOURS[2], 2.9),   # the last frame
])
def test_the_frame_on_screen_at_the_moment(tmp_path, at, colour, taken):
    frame = video_frames.grab(_clip(tmp_path), at)

    assert frame.mime_type == "image/png"
    assert (frame.width, frame.height) == (64, 32)
    assert frame.at_seconds == pytest.approx(taken, abs=1e-3)
    assert _close(_colour(frame), colour)


def test_a_moment_just_past_the_end_is_the_last_frame(tmp_path):
    """"the last frame" of a clip asked at its rounded length (its sound longer than its picture)."""
    frame = video_frames.grab(_clip(tmp_path), 3.0 + video_frames.END_SLACK_S - 0.01)

    assert frame.at_seconds == pytest.approx(2.9, abs=1e-3)
    assert _close(_colour(frame), COLOURS[2])


def test_a_moment_past_the_end_is_refused(tmp_path):
    with pytest.raises(video_frames.FrameRefused) as refused:
        video_frames.grab(_clip(tmp_path), 9.0)
    assert refused.value.code == "frame_time_out_of_range"


def test_a_moment_too_many_frames_past_its_keyframe_is_unreadable(tmp_path, monkeypatch):
    """One keyframe and endless frames after it would decode for as long as the uploader likes."""
    monkeypatch.setattr(video_frames, "MAX_DECODE_FRAMES", 5)
    assert video_frames.grab(_clip(tmp_path), 0.3).at_seconds == pytest.approx(0.3, abs=1e-3)
    with pytest.raises(video_frames.FrameRefused) as refused:
        video_frames.grab(_clip(tmp_path), 1.4)  # the keyframe at 0, fourteen frames on
    assert refused.value.code == "frame_unreadable"


def test_a_decode_past_its_deadline_is_unreadable(tmp_path, monkeypatch):
    monkeypatch.setattr(video_frames, "DECODE_DEADLINE_S", -1.0)
    with pytest.raises(video_frames.FrameRefused) as refused:
        video_frames.grab(_clip(tmp_path), 0.5)
    assert refused.value.code == "frame_unreadable"


def test_a_picture_past_the_pixel_cap_is_never_decoded_to_an_image(tmp_path, monkeypatch):
    monkeypatch.setattr(video_frames, "MAX_FRAME_PIXELS", 64 * 32 - 1)
    with pytest.raises(video_frames.FrameRefused) as refused:
        video_frames.grab(_clip(tmp_path), 0.5)
    assert refused.value.code == "frame_unreadable"


def test_a_negative_moment_is_refused(tmp_path):
    with pytest.raises(video_frames.FrameRefused) as refused:
        video_frames.grab(_clip(tmp_path), -1)
    assert refused.value.code == "frame_time_out_of_range"


def test_a_file_that_is_no_video_is_unreadable(tmp_path):
    junk = tmp_path / "junk.mp4"
    junk.write_bytes(b"not a video at all")
    with pytest.raises(video_frames.FrameRefused) as refused:
        video_frames.grab(str(junk), 0.5)
    assert refused.value.code == "frame_unreadable"


def test_a_playlist_named_video_never_makes_the_decoder_fetch_its_urls():
    """A stored key's extension comes from the user's file name: a "video" named .m3u8 must not open the HLS
    demuxer, which would GET every URL the playlist names from inside the back container."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    requested: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - http.server's name
            requested.append(self.path)
            if self.path.startswith("/v.m3u8"):
                port = self.server.server_address[1]
                body = (
                    "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:1\n#EXT-X-MEDIA-SEQUENCE:0\n"
                    f"#EXTINF:1.0,\nhttp://127.0.0.1:{port}/internal/seg.ts\n#EXT-X-ENDLIST\n"
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/v.m3u8?X-Amz-Signature=abc"
        with pytest.raises(video_frames.FrameRefused) as refused:
            video_frames.grab(url, 0.5)
    finally:
        server.shutdown()
        server.server_close()

    assert refused.value.code == "frame_unreadable"
    assert requested and all(path.startswith("/v.m3u8") for path in requested), requested


def test_a_png_past_the_cap_goes_as_a_jpeg():
    import numpy as np

    noise = Image.fromarray(np.random.default_rng(1).integers(0, 255, (256, 256, 3), dtype=np.uint8))
    data, mime = video_frames._encode(noise, max_bytes=150_000)  # its PNG is ~197 KB

    assert mime == "image/jpeg"
    assert len(data) <= 150_000
    assert Image.open(io.BytesIO(data)).format == "JPEG"


def test_a_library_video_s_frame_for_download_is_saved_nowhere(tmp_path, monkeypatch):
    # Media's Save frame → Download, where the browser could not: the still and its name, no file made.
    clip = _clip(tmp_path)
    monkeypatch.setattr(video_frames, "_video_row", lambda db, user_id, clip_id: ("k", clip, "ai-video-1.mp4", "f1"))
    monkeypatch.setattr(video_frames, "_source_url", lambda key, url: url)

    class Db:
        def rollback(self):
            pass

    frame, name, folder = video_frames.frame_of(Db(), "u", "c", 1.6)
    assert _close(_colour(frame), COLOURS[1]) and folder == "f1"
    assert video_frames.frame_file_name(name, frame) == "ai-video-1 frame 1.60s.png"


@pytest.mark.parametrize("code, status", [
    ("video_not_found", 404), ("frame_time_out_of_range", 422), ("frame_unreadable", 422),
])
def test_each_refusal_has_its_answer(code, status):
    answer = video_frames.http_refusal(video_frames.FrameRefused(code))
    assert answer.status_code == status


def test_agent_frame_needs_a_chat_video_a_moment_inside_it_and_nothing_else(monkeypatch):
    from app.agents.graph.agent_v2 import video_adapters
    from app.agents.graph.agent_v2.actions import VideoAction
    from app.agents.graph.agent_v2.video_frame_adapters import check, line

    monkeypatch.setattr(video_adapters, "_video_entry",
                        lambda state, n: {"id": "a", "n": 2, "seconds": 5.0} if n == 2 else None)
    assert check({}, 1, VideoAction(kind="video", quote="", from_video=2, frame_at=3.2)) == []
    assert check({}, 1, VideoAction(kind="video", quote="", from_video=2, frame_at=0)) == []
    codes = lambda a: [e["code"] for e in check({}, 1, a)]  # noqa: E731
    assert codes(VideoAction(kind="video", quote="", from_video=5, frame_at=1)) == ["no_such_frame_video"]
    assert codes(VideoAction(kind="video", quote="", from_video=2, frame_at=9)) == ["frame_time_out_of_range"]
    assert codes(VideoAction(kind="video", quote="", from_video=2, frame_at=1, prompt="x")) == ["frame_with_settings"]
    assert codes(VideoAction(kind="video", quote="", from_video=2, frame_at=1, upscale="flux")) == ["frame_with_settings"]
    assert codes(VideoAction(kind="video", quote="", from_video=2, frame_at=1, keep_frame=True)) == []
    assert line(2, 7, 3.2) == "The frame of Video 2 at 0:03.2 is Photo 7."
    assert line(2, 7, 3.2, True) == "The frame of Video 2 at 0:03.2 is Photo 7, saved to Media too."
    assert line(2, 7, 64.0, False) == "The frame of Video 2 at 1:04 is Photo 7, already in Media."


def test_agent_frame_is_numbered_after_the_chat_s_files():
    from types import SimpleNamespace

    from app.agents.graph.agent_v2.video_frame_adapters import _register
    from app.services.chat_attachments import registry

    held = [{"n": 1, "id": "v1", "url": "u", "mime": "video/mp4"}]
    state = {registry.REGISTRY_KEY: held}
    row = SimpleNamespace(id="p2", public_url="https://x/p.png", width=10, height=20, mime_type="image/png",
                          r2_key="k", expires_at=None, source_asset_id=None)
    assert _register(state, row) == 2
    assert state[registry.REGISTRY_KEY] is held and held[-1]["id"] == "p2" and held[-1]["n"] == 2
    assert _register(state, row) == 2 and len(held) == 2
