"""What the bytes of an ``attach_media_from_url`` download ARE, and what we keep.

Split out of ``mcp/media_fetch.py`` (seam: **the walk · the
body**) when video support pushed that module past the 500-line cap.
``media_fetch`` decides where we may go and opens the guarded stream; this
module is handed the stream's first bytes and its chunk iterator, and decides
the rest:

* **The sniff is the only input.** Magic bytes name the format, the format
  names the MIME and the stored extension. The ``Content-Type`` header and the
  URL extension are third-party claims and are ignored.
* **The sniff runs BEFORE any size cap.** An 8 MB image cap applied to a
  16 MB MP4 called it "an image larger than 8 MB" (live), so the
  cap is chosen by what the bytes turned out to be.
* **An image is kept in memory** (≤ 8 MB, ``media.MAX_IMAGE_SIZE``) and its
  header is checked by Pillow without decoding pixels.
* **A video is streamed to an anonymous temp file** under the caller's cap and
  never held in memory: an API container may have a few GB for all its workers. The
  file is unlinked the moment it is created (``tempfile.TemporaryFile``), so
  closing it — or the process dying — is what deletes it.
"""

from __future__ import annotations

import hashlib
import io
import logging
import tempfile
from dataclasses import dataclass
from typing import IO, Iterator

from app.mcp.errors import McpFailure, Unavailable
from app.services.media import MAX_IMAGE_SIZE

logger = logging.getLogger(__name__)

_MB = 1024 * 1024

#: Bytes read before the sniff. Enough for every image magic and for an
#: ``ftyp`` box's major brand plus a few compatible brands.
SNIFF_BYTES = 64

#: Decoder allow-list. Without it ``Image.open`` sniffs the format itself and a
#: hostile URL picks which Pillow decoder runs (the PSD and tile-extent CVEs
#: were both reachable that way). Exactly the four formats X accepts.
PIL_FORMATS = ["JPEG", "PNG", "GIF", "WEBP"]

#: The MIME and the stored file extension per sniffed image format.
MIME_BY_FORMAT = {
    "JPEG": ("image/jpeg", "jpg"),
    "PNG": ("image/png", "png"),
    "GIF": ("image/gif", "gif"),
    "WEBP": ("image/webp", "webp"),
}

#: ISO-BMFF brands that are an MP4 or a QuickTime movie — the two containers
#: ``media.ALLOWED_VIDEO_TYPES`` stores and X accepts. An ``ftyp`` box alone is
#: not a video: HEIC and AVIF photos and M4A audio carry one too, and storing
#: them as ``video/mp4`` would fail only at X's transcode, after scheduling.
_MOV_BRANDS = frozenset({b"qt  "})
_MP4_BRANDS = frozenset(
    {
        b"isom", b"iso2", b"iso3", b"iso4", b"iso5", b"iso6",
        b"mp41", b"mp42", b"avc1", b"M4V ", b"dash", b"mmp4", b"MSNV", b"XAVC",
    }
)
_NOT_VIDEO_BRANDS = frozenset(
    {
        b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1",
        b"avif", b"avis", b"M4A ", b"M4B ", b"M4P ",
    }
)


# --------------------------------------------------------------------------- #
# Refusals about the body — one code each, never an echo of the URL
# --------------------------------------------------------------------------- #
class MediaTooLarge(McpFailure):
    """``too_large``, carrying how many bytes were seen when we stopped.

    ``seen`` is what lets ``services/posts/media_from_url.py`` turn a video
    over the PLAN's cap into the plan's structured limit, exactly as
    ``media.request_upload`` does on the web.
    """

    code = "too_large"

    def __init__(self, message: str, *, seen: int, kind: str = "video") -> None:
        super().__init__(message)
        self.seen = seen
        #: What was too large: "video" (the plan's cap may bind) or "audio" (one cap on every plan).
        self.kind = kind


def image_too_large() -> McpFailure:
    return McpFailure(
        f"That image is larger than {MAX_IMAGE_SIZE // _MB} MB.", code="too_large"
    )


def video_too_large(cap: int, seen: int) -> MediaTooLarge:
    from app.services.networks.base import size_label

    return MediaTooLarge(f"That video is larger than {size_label(cap)}.", seen=seen)


def audio_too_large(cap: int, seen: int) -> MediaTooLarge:
    from app.services.networks.base import size_label

    return MediaTooLarge(f"That audio file is larger than {size_label(cap)}.", seen=seen, kind="audio")


def audio_not_taken() -> McpFailure:
    """An audio file where only images and video go (a chat photo, a post's media view)."""
    return McpFailure("That URL is an audio file; only images and video go here.", code="unsupported_media_type")


def file_too_large(cap: int) -> MediaTooLarge:
    """Refused from a ``Content-Length`` before the sniff: only a video could
    be that big, but the bytes have not said so yet."""
    return MediaTooLarge(
        f"That file is larger than {cap // _MB} MB, the most Postory attaches "
        "from a URL.",
        seen=cap + 1,
    )


def video_too_slow(deadline_s: float, what: str = "video") -> McpFailure:
    return McpFailure(
        f"That {what} did not finish downloading within {int(deadline_s)} seconds.",
        code="too_large",
        hint=f"Use a smaller or shorter {what}.",
    )


def not_an_image(audio: bool = True) -> McpFailure:
    """``audio``: the caller takes audio (``fetch_media``'s ``audio_max_bytes``), so the formats list names it."""
    kinds = ("JPEG, PNG, GIF and WEBP images, MP4 or MOV video and MP3, M4A, WAV or OGG audio" if audio
             else "JPEG, PNG, GIF and WEBP images and MP4 or MOV video")
    return McpFailure(
        f"That URL did not return media Postory can read. {kinds} are supported.",
        code="not_an_image",
    )


# --------------------------------------------------------------------------- #
# Sniffing
# --------------------------------------------------------------------------- #
def _video_brand(data: bytes) -> bytes | None:
    """The ``ftyp`` brand that makes this an MP4/MOV, or None.

    The major brand decides when it is known; an unknown one falls back to the
    compatible brands listed in the same box, unless the major brand says
    photo or audio.
    """
    if data[4:8] != b"ftyp":
        return None
    major = data[8:12]
    if major in _MOV_BRANDS or major in _MP4_BRANDS:
        return major
    if major in _NOT_VIDEO_BRANDS:
        return None
    box_end = min(int.from_bytes(data[0:4], "big"), len(data))
    for offset in range(16, box_end - 3, 4):
        brand = data[offset:offset + 4]
        if brand in _MOV_BRANDS or brand in _MP4_BRANDS:
            return brand
    return None


#: ``ftyp`` major brands of an audio-only MPEG-4 file (iTunes audio, audiobook).
#: ``M4P `` is DRM-protected and stays out.
_AUDIO_BRANDS = frozenset({b"M4A ", b"M4B "})


def _mp3_frame(data: bytes) -> bool:
    """An MPEG audio Layer III frame header: the 11-bit sync, a real version, Layer
    III, and a bitrate and sample rate that are not the reserved values."""
    if len(data) < 4 or data[0] != 0xFF or data[1] & 0xE0 != 0xE0:
        return False
    version, layer = (data[1] >> 3) & 0x03, (data[1] >> 1) & 0x03
    bitrate, rate = data[2] >> 4, (data[2] >> 2) & 0x03
    return version != 0x01 and layer == 0x01 and bitrate not in (0x00, 0x0F) and rate != 0x03


def audio_mime(data: bytes) -> tuple[str, str] | None:
    """``(mime, ext)`` when the bytes are MP3, M4A, WAV or OGG audio, else None.

    MP3: an ID3v2 tag or a Layer III frame; M4A: an ``ftyp`` whose major brand is
    audio (a video brand stays video); WAV: ``RIFF….WAVE``; OGG: ``OggS``."""
    if data[:3] == b"ID3" or _mp3_frame(data):
        return "audio/mpeg", "mp3"
    if data[4:8] == b"ftyp" and data[8:12] in _AUDIO_BRANDS:
        return "audio/mp4", "m4a"
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "audio/wav", "wav"
    if data[:4] == b"OggS":
        return "audio/ogg", "ogg"
    return None


def sniff_format(data: bytes) -> str | None:
    """The format the BYTES are, or None. ``"VIDEO"`` for an MP4/MOV container,
    ``"AUDIO"`` for MP3, M4A, WAV or OGG (:func:`audio_mime`).

    Deliberately tiny and deliberately first: everything downstream — the
    stored MIME, the R2 key's extension, which cap applies, which Pillow
    decoder may run — is decided here and nowhere else.
    """
    if data[:3] == b"\xff\xd8\xff":
        return "JPEG"
    if data[:4] == b"\x89\x50\x4e\x47":
        return "PNG"
    if data[:4] == b"GIF8":
        return "GIF"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "WEBP"
    if _video_brand(data) is not None:
        return "VIDEO"
    if audio_mime(data) is not None:
        return "AUDIO"
    return None


def video_mime(data: bytes) -> tuple[str, str]:
    """``(mime, ext)`` for sniffed video bytes."""
    if _video_brand(data) in _MOV_BRANDS:
        return "video/quicktime", "mov"
    return "video/mp4", "mp4"


# --------------------------------------------------------------------------- #
# What came back
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Fetched:
    """An image: the bytes, and what they really are.

    ``mime`` and ``ext`` are derived from the magic bytes, never from the
    response header or the URL. ``sha256`` is what the audit row carries in
    place of the content.
    """

    data: bytes
    mime: str
    ext: str
    width: int
    height: int

    media_type = "image"

    @property
    def size(self) -> int:
        return len(self.data)

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()

    def close(self) -> None:
        """Nothing to release; here so both results close the same way."""


@dataclass
class FetchedVideo:
    """A video spooled to an anonymous temp file. The caller MUST ``close()``
    it — in a ``finally`` — which is what deletes the file."""

    file: IO[bytes]
    size: int
    mime: str
    ext: str
    sha256: str

    media_type = "video"

    def close(self) -> None:
        try:
            self.file.close()
        except OSError:
            logger.error("Failed to close a spooled MCP video", exc_info=True)


@dataclass
class FetchedAudio(FetchedVideo):
    """An audio file spooled to an anonymous temp file, as a video is, with its
    length read from the bytes (None: not read). The caller MUST ``close()`` it."""

    duration_seconds: float | None = None

    media_type = "audio"


# --------------------------------------------------------------------------- #
# Reading the body
# --------------------------------------------------------------------------- #
def read_prefix(chunks: Iterator[bytes]) -> bytes:
    """At least ``SNIFF_BYTES`` (or the whole body, if shorter) — no more than
    one transport read past it."""
    prefix = b""
    for chunk in chunks:
        prefix += chunk
        if len(prefix) >= SNIFF_BYTES:
            break
    return prefix


def _dimensions(data: bytes, pil_format: str) -> tuple[int, int]:
    """Confirm the bytes really are that format, and read the dimensions.

    Two opens because ``verify()`` leaves the image object unusable, and
    neither one decodes pixels: ``verify`` walks the structure and ``size``
    comes off the header.
    """
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data), formats=[pil_format]) as img:
            width, height = img.size
        with Image.open(io.BytesIO(data), formats=[pil_format]) as img:
            img.verify()
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        # Pillow refuses past 2x MAX_IMAGE_PIXELS (and warns past 1x, which the
        # test suite turns into an error) from INSIDE ``open``, so this lands
        # before the explicit ceiling below ever runs. Caught first: the
        # blanket clause would call a 40 000 x 40 000 PNG "not an image", which
        # sends an agent looking for a corrupt file instead of a smaller one.
        raise image_too_large() from exc
    except Exception as exc:
        raise not_an_image() from exc
    if width <= 0 or height <= 0:
        raise not_an_image()
    ceiling = getattr(Image, "MAX_IMAGE_PIXELS", None)
    if ceiling and width * height > ceiling:
        # A decompression bomb: 8 MB of PNG can expand to gigabytes, and the
        # publisher would be the thing that decodes it.
        raise image_too_large()
    return width, height


def read_image(prefix: bytes, chunks: Iterator[bytes], sniffed: str) -> Fetched:
    """The rest of an image, in memory, under ``MAX_IMAGE_SIZE``."""
    parts = [prefix]
    total = len(prefix)
    if total > MAX_IMAGE_SIZE:
        raise image_too_large()
    for chunk in chunks:
        total += len(chunk)
        if total > MAX_IMAGE_SIZE:
            raise image_too_large()
        parts.append(chunk)
    data = b"".join(parts)
    mime, ext = MIME_BY_FORMAT[sniffed]
    width, height = _dimensions(data, sniffed)
    return Fetched(data=data, mime=mime, ext=ext, width=width, height=height)


def spool_video(prefix: bytes, chunks: Iterator[bytes], cap: int) -> FetchedVideo:
    """The rest of a video, to a temp file, under ``cap`` bytes.

    The file is closed (and so deleted) on every failure here; on success it
    is handed over rewound, and closing it becomes the caller's job.
    """
    mime, ext = video_mime(prefix)
    spool, total, sha = _spool(prefix, chunks, cap, video_too_large)
    return FetchedVideo(file=spool, size=total, mime=mime, ext=ext, sha256=sha)


def spool_audio(prefix: bytes, chunks: Iterator[bytes], cap: int) -> FetchedAudio:
    """The rest of an audio file, to a temp file under ``cap`` bytes, and its length."""
    from app.services.media_audio import read_audio_facts

    mime, ext = audio_mime(prefix) or ("audio/mpeg", "mp3")
    spool, total, sha = _spool(prefix, chunks, cap, audio_too_large)
    return FetchedAudio(file=spool, size=total, mime=mime, ext=ext, sha256=sha,
                        duration_seconds=read_audio_facts(spool))


def _spool(prefix: bytes, chunks: Iterator[bytes], cap: int, too_large) -> tuple[IO[bytes], int, str]:
    """``(file, size, sha256)`` of the body written to a temp file, rewound."""
    digest = hashlib.sha256()
    try:
        spool = tempfile.TemporaryFile(prefix="postory-mcp-media-")
    except OSError as exc:
        raise _spool_unavailable() from exc
    try:
        total = 0
        for chunk in _with_prefix(prefix, chunks):
            total += len(chunk)
            if total > cap:
                raise too_large(cap, total)
            digest.update(chunk)
            spool.write(chunk)
        spool.flush()
        spool.seek(0)
    except OSError as exc:
        spool.close()
        raise _spool_unavailable() from exc
    except BaseException:
        spool.close()
        raise
    return spool, total, digest.hexdigest()


def _with_prefix(prefix: bytes, chunks: Iterator[bytes]) -> Iterator[bytes]:
    yield prefix
    yield from chunks


def _spool_unavailable() -> Unavailable:
    """The disk the temp file lives on refused (full, read-only). Logged here:
    the registry reports only ``internal_error`` to Analytics."""
    logger.error(
        "MCP media attach: could not spool a video to a temp file",
        exc_info=True,
        extra={"failure_kind": "mcp_media_spool_unavailable"},
    )
    return Unavailable(
        "Postory could not take in that video right now; nothing was attached. "
        "Try again later.",
        code="storage_unavailable",
    )
