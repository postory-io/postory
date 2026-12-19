"""A video frame from a photo: centre-cropped to the shape, upright by
EXIF, the long side and the JPEG bounded, a data URL; bad bytes refused."""

from __future__ import annotations

import base64
import io

import pytest
from PIL import Image

from app.services.videos import frames
from app.services.videos.frames import crop_box, prepare_frame
from app.services.videos.generate import VideoFailure


def encode(img: Image.Image, fmt: str = "JPEG", **kw) -> bytes:
    buf = io.BytesIO()
    img.save(buf, fmt, **kw)
    return buf.getvalue()


def decode(url: str) -> tuple[Image.Image, bytes]:
    assert url.startswith("data:image/jpeg;base64,")
    raw = base64.b64decode(url.split(",", 1)[1])
    return Image.open(io.BytesIO(raw)), raw


def test_a_4_3_photo_is_cropped_to_9_16_from_its_centre():
    # 1200 x 900: a red left third, a green middle, a blue right third.
    img = Image.new("RGB", (1200, 900), (0, 200, 0))
    img.paste((220, 0, 0), (0, 0, 400, 900))
    img.paste((0, 0, 220), (800, 0, 1200, 900))
    out, raw = decode(prepare_frame(encode(img), "9:16"))
    assert out.format == "JPEG"
    assert abs(out.width / out.height - 9 / 16) < 0.01
    assert out.height == 900 and out.width == 506
    # The centre crop (x 347-853 of the source): green in the middle, an equal sliver of
    # red on the left and of blue on the right.
    rgb = out.convert("RGB")
    assert rgb.getpixel((253, 450))[1] > 150
    assert rgb.getpixel((20, 450))[0] > 150 and rgb.getpixel((485, 450))[2] > 150
    assert rgb.getpixel((80, 450))[1] > 150 and rgb.getpixel((425, 450))[1] > 150
    assert crop_box(1200, 900, "9:16") == (347, 0, 853, 900)


def test_long_side_and_size_bounds():
    big = Image.effect_noise((4000, 3000), 120).convert("RGB")
    out, raw = decode(prepare_frame(encode(big, quality=95), "16:9"))
    assert max(out.size) <= frames.FRAME_MAX_SIDE == 1920
    assert out.size == (1920, 1080)
    assert len(raw) <= frames.FRAME_MAX_BYTES


def test_square_and_tall_inputs():
    out, _ = decode(prepare_frame(encode(Image.new("RGB", (600, 1000), "white"), "PNG"), "1:1"))
    assert out.size == (600, 600)
    out, _ = decode(prepare_frame(encode(Image.new("RGB", (600, 1000), "white"), "PNG"), "16:9"))
    assert out.size == (600, 338)


def test_exif_orientation_is_applied_before_the_crop():
    # Stored 1600 x 900 landscape, EXIF says rotate 90: upright it is a 900 x 1600 portrait.
    img = Image.new("RGB", (1600, 900), (10, 10, 10))
    exif = Image.Exif()
    exif[0x0112] = 6
    out, _ = decode(prepare_frame(encode(img, exif=exif.tobytes()), "9:16"))
    assert out.size == (900, 1600)


def test_transparent_png_and_gif_flatten_on_white():
    rgba = Image.new("RGBA", (400, 400), (0, 0, 0, 0))
    out, _ = decode(prepare_frame(encode(rgba, "PNG"), "1:1"))
    assert out.convert("RGB").getpixel((200, 200))[0] > 240
    gif = Image.new("P", (400, 400))
    out, _ = decode(prepare_frame(encode(gif, "GIF"), "1:1"))
    assert out.size == (400, 400)


@pytest.mark.parametrize("data", [b"", b"not an image", b"\x89PNG\r\n\x1a\n" + b"\x00" * 40])
def test_bad_bytes_are_frame_unreadable(data):
    with pytest.raises(VideoFailure) as err:
        prepare_frame(data, "9:16")
    assert err.value.code == "frame_unreadable"


def test_a_sliver_is_frame_unreadable():
    with pytest.raises(VideoFailure) as err:
        prepare_frame(encode(Image.new("RGB", (2000, 10), "white"), "PNG"), "9:16")
    assert err.value.code == "frame_unreadable"


def test_no_photo_is_sent_smaller_than_a_model_takes():
    """HappyWan failed a 96 px avatar after the wait: "Media dimensions are outside the supported range"."""
    out, _ = decode(frames.prepare_reference_photo(encode(Image.new("RGB", (96, 96), "red"), "PNG")))
    assert out.size == (320, 320)
    out, _ = decode(prepare_frame(encode(Image.new("RGB", (200, 200), "red"), "PNG"), "9:16"))
    assert min(out.size) >= 320 and abs(out.width / out.height - 9 / 16) < 0.01
    # A wide logo stays whole, on white.
    out, _ = decode(frames.prepare_reference_photo(encode(Image.new("RGB", (2400, 150), "red"), "PNG")))
    assert out.size == (1280, 320)
    assert out.getpixel((640, 160))[1] < 60 and min(out.getpixel((640, 20))) > 240
    out, _ = decode(frames.prepare_reference_photo(encode(Image.new("RGB", (900, 700), "red"), "PNG")))
    assert out.size == (900, 700)
