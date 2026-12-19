"""``media_image_size.checked_image_size``: the upload confirm's image check.

Bytes that open as no allowed image are refused; a valid image whose header lies past
the 256 KB head is read whole and kept. Storage is a dict behind ``read_range``.
"""

from __future__ import annotations

import io
import os
import struct
import zlib

import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from app.services import media_image_size
from app.services.media_image_size import HEAD_BYTES, UnreadableImage, checked_image_size, stored_image_size
from tests.support.images import DAMAGED_GIF, jpeg_with_big_xmp


def _picture(size=(48, 32)) -> Image.Image:
    return Image.radial_gradient("L").resize(size).convert("RGB")


def _save(img: Image.Image, fmt: str, **params) -> bytes:
    out = io.BytesIO()
    img.save(out, format=fmt, **params)
    return out.getvalue()


def _phone_jpeg() -> bytes:
    """A camera JPEG turned a quarter by its EXIF orientation: it shows 32x48."""
    exif = Image.Exif()
    exif[0x0112] = 6
    return _save(_picture((48, 32)), "JPEG", exif=exif.tobytes())


def _png_with_big_chunk() -> bytes:
    info = PngInfo()
    info.add_text("blob", os.urandom(200_000).hex())  # ~400 KB before IDAT
    body = _save(_picture(), "PNG", pnginfo=info)
    assert len(body) > HEAD_BYTES
    return body


def _animated_gif() -> bytes:
    frames = [_picture().convert("P"), _picture().rotate(90).convert("P")]
    return _save(frames[0], "GIF", save_all=True, append_images=frames[1:], duration=100, loop=0)


def _mpo() -> bytes:
    """What a phone JPEG with a second picture (a depth map) opens as."""
    return _save(_picture(), "MPO", save_all=True, append_images=[_picture((24, 16))])


@pytest.fixture()
def stored(monkeypatch):
    """``{key: bytes}`` behind ``r2_storage.read_range``; ``reads`` logs each read's length."""
    objects: dict[str, bytes] = {}
    reads: list[int] = []

    def read_range(key, start, length, bucket=None):
        reads.append(length)
        return objects[key][start:start + length]

    monkeypatch.setattr(media_image_size.r2_storage, "read_range", read_range)
    objects["reads"] = reads  # type: ignore[assignment]
    return objects


def _check(stored, body: bytes):
    stored["k"] = body
    return checked_image_size("k", len(body))


@pytest.mark.parametrize("make, size", [
    (lambda: _save(_picture(), "PNG"), (48, 32)),
    (lambda: _save(_picture(), "WEBP"), (48, 32)),
    (lambda: _save(_picture(), "JPEG"), (48, 32)),
    (_phone_jpeg, (32, 48)),
    (_mpo, (48, 32)),
    (_animated_gif, (48, 32)),
], ids=["png", "webp", "jpeg", "phone-jpeg-exif", "mpo", "animated-gif"])
def test_a_valid_image_gives_its_size_from_one_read(stored, make, size):
    assert _check(stored, make()) == size
    assert stored["reads"] == [len(stored["k"])]


@pytest.mark.parametrize("make", [jpeg_with_big_xmp, _png_with_big_chunk], ids=["jpeg-big-xmp", "png-big-chunk"])
def test_a_header_past_the_head_is_read_whole_and_kept(stored, make):
    body = make()
    assert len(body) > HEAD_BYTES
    assert _check(stored, body) == (48, 32)
    assert stored["reads"] == [HEAD_BYTES, len(body)]


def test_a_damaged_gif_is_refused(stored):
    with pytest.raises(UnreadableImage):
        _check(stored, DAMAGED_GIF)
    assert stored["reads"] == [len(DAMAGED_GIF)]  # the head was the whole file


def test_a_damaged_file_larger_than_the_head_is_refused_after_the_whole_read(stored):
    body = b"GIF89a" + os.urandom(HEAD_BYTES)
    with pytest.raises(UnreadableImage):
        _check(stored, body)
    assert stored["reads"] == [HEAD_BYTES, len(body)]


def test_an_image_of_a_type_we_do_not_take_is_refused(stored):
    with pytest.raises(UnreadableImage):
        _check(stored, _save(_picture(), "BMP"))


def test_a_storage_error_refuses_nothing(monkeypatch):
    def fail(*_args, **_kwargs):
        raise OSError("R2 down")

    monkeypatch.setattr(media_image_size.r2_storage, "read_range", fail)
    assert checked_image_size("k", 1000) is None


def test_an_empty_object_is_refused_without_a_read(stored):
    """qa: a 0-byte image confirmed 200 and was posted."""
    with pytest.raises(UnreadableImage):
        _check(stored, b"")
    assert stored["reads"] == []


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def _png_with(kind: bytes, data: bytes) -> bytes:
    """A 48x32 PNG with one more chunk before its IDAT."""
    png = _save(_picture(), "PNG")
    return png[:33] + _chunk(kind, data) + png[33:]


_TWO_MB = os.urandom(1024) * 2048  # compresses to a few KB, opens past Pillow's 1 MB cap


@pytest.mark.parametrize("make", [
    lambda: _png_with(b"iCCP", b"icc\x00\x00" + zlib.compress(b"\x00" * 1_500_000)),
    lambda: _png_with(b"zTXt", b"note\x00\x00" + zlib.compress(_TWO_MB)),
    lambda: _png_with(b"iTXt", b"note\x00\x01\x00\x00\x00" + zlib.compress(_TWO_MB)),
], ids=["big-iccp", "big-ztxt", "big-itxt"])
def test_a_png_past_pillows_metadata_limit_is_kept_with_its_header_size(stored, make):
    """qa: valid PNGs Pillow stops at MAX_TEXT_CHUNK were refused as damaged."""
    assert _check(stored, make()) == (48, 32)


def test_an_image_past_pillows_pixel_limit_is_kept(stored, monkeypatch):
    """qa: a 13500x13400 PNG (DecompressionBombError) was refused as damaged; the
    limit is narrowed for the test, never lifted by the check."""
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)
    assert _check(stored, _save(_picture((20, 12)), "PNG")) == (20, 12)  # 240 px: the bomb error
    assert _check(stored, _save(_picture((12, 12)), "PNG")) == (12, 12)  # 144 px: the warning
    assert _check(stored, _save(_picture((20, 12)), "JPEG")) == (20, 12)
    assert Image.MAX_IMAGE_PIXELS == 100


def test_a_gif_past_the_pixel_limit_stays_refused(stored, monkeypatch):
    """GIF checks the pixel count inside its own parsing, so past it nothing of its
    structure was read — and GIF89a with random bytes names a huge screen."""
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)
    with pytest.raises(UnreadableImage):
        _check(stored, _animated_gif())


def test_stored_image_size_still_never_fails(stored):
    stored["k"] = DAMAGED_GIF
    assert stored_image_size("k", len(DAMAGED_GIF)) is None


# --- open_to_send: a send decodes at most SEND_MAX_PIXELS ---


def test_open_to_send_keeps_an_image_under_the_ceiling_whole(monkeypatch):
    monkeypatch.setattr(media_image_size, "SEND_MAX_PIXELS", 48 * 32)
    with media_image_size.open_to_send(_save(_picture((48, 32)), "PNG")) as img:
        img.load()
        assert img.size == (48, 32)


def test_open_to_send_decodes_a_large_jpeg_at_a_fraction(monkeypatch):
    monkeypatch.setattr(media_image_size, "SEND_MAX_PIXELS", 1200)
    with media_image_size.open_to_send(_save(_picture((160, 120)), "JPEG")) as img:
        img.load()
        assert img.size == (40, 30)  # 1/4: 1/2 would still be 4800 pixels, 1/8 needlessly small


def test_open_to_send_refuses_a_large_png(monkeypatch):
    monkeypatch.setattr(media_image_size, "SEND_MAX_PIXELS", 1000)
    with pytest.raises(media_image_size.TooLargeToSend):
        media_image_size.open_to_send(_save(_picture((160, 120)), "PNG"))


def test_open_to_send_reads_a_jpeg_past_pillows_bomb_error_at_a_fraction(monkeypatch):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)  # 160x120 is past 2x: an error
    monkeypatch.setattr(media_image_size, "SEND_MAX_PIXELS", 1200)
    with media_image_size.open_to_send(_save(_picture((160, 120)), "JPEG")) as img:
        img.load()
        assert img.size == (40, 30)
    with pytest.raises(media_image_size.TooLargeToSend):
        media_image_size.open_to_send(_save(_picture((160, 120)), "PNG"))


def test_open_to_send_refuses_a_large_progressive_jpeg(monkeypatch):
    # A draft does not shrink a progressive decode's memory: it would hold the full-size coefficients.
    monkeypatch.setattr(media_image_size, "SEND_MAX_PIXELS", 1200)
    with pytest.raises(media_image_size.TooLargeToSend):
        media_image_size.open_to_send(_save(_picture((160, 120)), "JPEG", progressive=True))
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)
    with pytest.raises(media_image_size.TooLargeToSend):
        media_image_size.open_to_send(_save(_picture((160, 120)), "JPEG", progressive=True))
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", None)
    monkeypatch.setattr(media_image_size, "SEND_MAX_PIXELS", 160 * 120)
    with media_image_size.open_to_send(_save(_picture((160, 120)), "JPEG", progressive=True)) as img:
        img.load()
        assert img.size == (160, 120)  # under the ceiling it sends whole
