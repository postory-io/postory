"""Pillow decoder allow-lists on every path that opens untrusted bytes.

Media reaches R2 through a presigned URL with only a *client-declared* mime, and
share-card images are fetched from arbitrary remote hosts — so the bytes are
never what the mime says they are. ``Image.open`` sniffs the real format from
magic bytes, which hands an attacker their pick of Pillow's decoders (the PSD /
integer-overflow CVEs land in the Celery worker that holds the Fernet key).
Every call site therefore passes an explicit ``formats=`` allow-list; anything
outside it must be refused *before* it is parsed, while the formats we actually
accept keep working.

The list is per-site, not global. Upload paths (Bluesky publish, share cards)
allow exactly ``ALLOWED_IMAGE_TYPES`` — JPEG/PNG/WEBP/GIF. PSD — the decoder
behind the out-of-bounds-write CVE — is on no list.
"""

from io import BytesIO

from PIL import Image

from app.services.bluesky.publish import MAX_IMAGE_BYTES, _prepare_image


def _encode(fmt: str, size: tuple[int, int] = (200, 200)) -> bytes:
    """A solid image encoded in ``fmt`` (BMP/PPM stand in for "not allow-listed")."""
    buf = BytesIO()
    Image.new("RGB", size, (12, 34, 56)).save(buf, format=fmt)
    return buf.getvalue()


# --- bluesky publish -------------------------------------------------------


def test_bluesky_prepare_image_decodes_allowlisted():
    raw = _encode("JPEG")
    assert _prepare_image(raw, "image/jpeg") == (raw, "image/jpeg", 200, 200)


def test_bluesky_prepare_image_never_decodes_bmp():
    # Under the cap the bytes pass through untouched, but the 0×0 size proves
    # Pillow was never allowed to parse them (pre-fix: reported 200×200).
    raw = _encode("BMP")
    assert _prepare_image(raw, "image/bmp") == (raw, "image/bmp", 0, 0)


def test_bluesky_prepare_image_drops_oversized_bmp():
    # Oversized + undecodable is the existing "can't shrink it" path: dropped
    # rather than re-encoded through the BMP decoder.
    raw = _encode("BMP", (800, 800))
    assert len(raw) > MAX_IMAGE_BYTES
    assert _prepare_image(raw, "image/bmp") is None


def test_bluesky_prepare_image_still_reencodes_oversized_jpeg():
    raw = Image.new("RGB", (4000, 4000))
    for x in range(0, 4000, 7):
        raw.paste((x % 255, (x * 3) % 255, (x * 7) % 255), (x, 0, x + 7, 4000))
    buf = BytesIO()
    raw.save(buf, format="JPEG", quality=100)
    oversized = buf.getvalue()
    assert len(oversized) > MAX_IMAGE_BYTES

    data, mime, w, h = _prepare_image(oversized, "image/jpeg")
    assert mime == "image/jpeg"
    assert len(data) <= MAX_IMAGE_BYTES
    assert (w, h) != (0, 0)
