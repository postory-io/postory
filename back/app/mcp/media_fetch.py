"""Download one image or video from a public URL, for ``attach_media_from_url``.

An agent hands us a URL and we fetch it from inside the Docker network with a
service account's reach — so this is the most attackable surface in the whole
MCP catalog, and every rule below is load-bearing (§15 SSRF row).

* **SSRF.** ``url_safety`` does the hard part: one DNS resolution per host
  (``DnsPin``), the connection goes to the address that passed validation
  (``pinned_transport_sync``), every redirect hop is re-validated, and the body
  is streamed under a byte cap. On top of that core we add a ``hop_check``
  applied to the initial URL *and* every hop: **https only, no userinfo, no IP
  literal, port 443 or none**. ``_check_url`` alone accepts ``http``, a public
  IP literal, userinfo and any port, so a public CDN URL could 302 down to
  ``http://10.0.0.5:8080/`` and only the extra veto stops it.
* **The sniffed bytes decide the type, and then the cap.** Headers and the URL
  extension are third-party claims. The first bytes are read, sniffed, and
  only then is a size cap chosen: an image is kept in memory under 8 MB, an
  MP4/MOV is streamed to a temp file under the caller's video cap
  (``mcp/media_bodies.py``, which owns everything about the body).
* **One streaming request.** ``url_safety.safe_stream_sync`` hands the final
  body back unread, under the same guard as ``safe_fetch_sync``. Buffering the
  body would not fit: the video cap is 4 GB, more than an API container's
  memory for all its workers.
* **``admit`` runs between the sniff and the body.** The caller's rules that
  depend on the type — X's one-video-per-part, no mixing — refuse after ~64
  bytes, not after the download.

Synchronous on purpose: the whole operation — validate, fetch, write one row,
upload, confirm, compensate on failure — is one linear sync function on a
worker thread, which is what makes the compensation path readable.
"""

from __future__ import annotations

import ipaddress
import logging
from typing import Callable, Optional, Union
from urllib.parse import urlparse

import httpx

from app.mcp.errors import McpFailure
from app.mcp.media_bodies import (
    MIME_BY_FORMAT,
    Fetched,
    FetchedVideo,
    audio_mime,
    audio_not_taken,
    audio_too_large,
    file_too_large,
    image_too_large,
    not_an_image,
    read_image,
    read_prefix,
    sniff_format,
    spool_audio,
    spool_video,
    video_mime,
    video_too_large,
    video_too_slow,
)
from app.services.media import MAX_IMAGE_SIZE
from app.utils.url_safety import (
    DnsPin,
    ResponseTooLargeError,
    UnsupportedContentEncodingError,
    pinned_transport_sync,
    safe_stream_sync,
)

logger = logging.getLogger(__name__)

#: ``url_safety`` counts REQUESTS, not followed hops: its loop makes at most
#: ``max_redirects`` requests, so 4 is "the initial GET plus three redirects
#: re-validated" — the plan's number — and a fourth 30x comes back as a
#: redirect response, which :func:`fetch_media` refuses. Lower than the
#: library default of 5: a hosted file has no business bouncing more than a
#: CDN hop or two, and every extra hop is another chance to land somewhere
#: private.
MAX_REDIRECTS = 4

#: Per-OPERATION limits only — 5 s to connect, 10 s between reads, 30 s to
#: write or to wait for the pool. httpx has no total timeout, so these alone
#: let a server that sends one byte every 9 s stream forever inside
#: ``read=10``; ``TOTAL_DEADLINE_S`` is what actually bounds the fetch.
#: ``url_safety`` also shrinks each of these to whatever is left of that
#: deadline, so none of them can outlive it (``url_safety.bounds``).
TIMEOUT = httpx.Timeout(30.0, connect=5.0, read=10.0)

#: Total wall clock for the whole walk, redirects and body included — for a
#: video too, which is what makes it the practical size limit on a slow host.
#: Deliberately under the MEDIA tool class's 30 s timeout: the tool body runs on
#: a worker thread (``anyio.to_thread.run_sync``, ``abandon_on_cancel=False``),
#: so the registry's ``anyio.fail_after`` cannot cancel it and cannot return
#: the thread's capacity token. The fetch has to end itself, and with room to
#: spare so the tool reports a refusal rather than a timeout.
#:
#: ``url_safety`` clamps every socket operation to the remaining budget inside
#: its pinned transport, so connect, head and body together end AT the
#: deadline. The room left over is for the one phase nobody can bound
#: in-process — a ``getaddrinfo`` already started (``url_safety._resolve``) —
#: and, for a video, for the R2 upload that follows
#: (``services/posts/media_from_url.VIDEO_BUDGET_S``). 25.0 was wrong before:
#: ~35 s handed the agent ``timeout`` — worker thread still held — instead of
#: the ``unreachable_url`` it can act on.
TOTAL_DEADLINE_S = 18.0

#: Many CDNs 403 a request with no browser-ish headers, and some pick the
#: response format from ``Accept`` — advertise only what we can store.
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "image/webp,image/png,image/jpeg,image/gif,video/mp4,video/quicktime,audio/*",
    # Images and video are compressed already. Enforced on responses too: a
    # hostile server can ignore this request header.
    "Accept-Encoding": "identity",
}

#: Content types that are never media, refused before anything is read.
#:
#: Narrow on purpose: only a page or a document whatever its bytes turn out to
#: be. A header is a third-party claim, never the authority. ``application/
#: octet-stream`` is what S3, R2 and most CDNs serve when nobody set a type, and
#: refusing it told the agent "link straight to the image" about a link that
#: already was straight to the file — a loop it cannot get out of. ``text/plain``
#: is the same lesson again: Google Cloud Storage served
#: ElevenLabs' voice preview MP3 (bytes "ID3…") as ``text/plain``, and the whole
#: ``text/`` tree refused here read as "a web page". So every other type, a
#: missing header, octet-stream, ``text/plain`` and any wrong label included,
#: goes to the sniff, which reads only the first bytes and refuses what it does
#: not recognise there (a real HTML body still reads as a web page).
REJECTED_CONTENT_TYPES = frozenset(
    {
        "text/html",
        "application/xhtml+xml",
        "application/msword",
        "application/pdf",
        "application/vnd.ms-excel",
        "application/vnd.ms-powerpoint",
        "application/vnd.oasis.opendocument.presentation",
        "application/vnd.oasis.opendocument.spreadsheet",
        "application/vnd.oasis.opendocument.text",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/rtf",
    }
)

#: The first bytes of an HTML body (after a BOM and blanks), case-insensitive.
_HTML_STARTS = (b"<!doctype html", b"<html", b"<head", b"<body")


def _is_html(prefix: bytes) -> bool:
    return prefix.lstrip(b"\xef\xbb\xbf \t\r\n").lower().startswith(_HTML_STARTS)


def _expected(audio: bool) -> str:
    """What the caller takes, in the refusal's words."""
    return "media file (image, video or audio)" if audio else "image or video file"


def web_page(audio: bool = False) -> McpFailure:
    """A link that opens a web page (its header, or its bytes): the agent links the file itself."""
    return McpFailure(
        f"That URL returned a web page, not a {_expected(audio)}. Link straight to the file.",
        code="unsupported_media_type",
    )


#: ``admit(media_type, mime, declared_size)`` — the caller's type-dependent
#: rules, run after the sniff and before the body. Raises to refuse.
Admit = Callable[[str, str, Optional[int]], None]


def reject_non_media(response: httpx.Response, *, audio: bool = False) -> None:
    """Refuse a web page or a document from its HEADERS, before its body is read.

    Passed to the guard as its ``response_check``, so a wrong link — the single
    most likely mistake an agent makes here — costs nothing.

    Only a header that is a page or document whatever its bytes say gets a
    refusal here (:data:`REJECTED_CONTENT_TYPES`). Anything else — a generic or
    wrong type, ``text/plain``, a missing header — is passed on to the sniff. A
    header is a third-party claim, and this check exists only to make the
    commonest mistake free, never to become the authority. ``audio``: the caller
    takes audio, so the refusal names a media file, never "an image".

    Raises ``McpFailure`` and NOT a ``ValueError`` — :func:`fetch_media`'s
    ``except ValueError`` means "unsafe URL" and would relabel this as
    ``private_address``.
    """
    if response.status_code >= 400:
        # An error page is HTML, and calling that "not an image file" would
        # send an agent to fix its link when the link is fine and the server
        # said no. ``fetch_media``'s status check gives ``unreachable_url``.
        return
    content_type = (
        (response.headers.get("content-type") or "").split(";")[0].strip().lower()
    )
    if content_type in REJECTED_CONTENT_TYPES:
        raise web_page(audio)


# --------------------------------------------------------------------------- #
# Refusals about the URL — one code each, and never an echo of it
# --------------------------------------------------------------------------- #
def _unfetchable() -> McpFailure:
    """One code for every "we will not go there" refusal.

    A downgraded scheme, an IP literal, userinfo, an odd port and an address
    that resolves private are the same answer to the agent — fetch a normal
    public https URL — and splitting them into five codes would tell a prober
    which check it tripped.
    """
    return McpFailure(
        "That URL is not one Postory will fetch. Use a public https:// "
        "URL on a normal domain name.",
        code="private_address",
    )


#: The two schemes a web link can start with. Anything else — ``sandbox:``,
#: ``file:``, ``data:``, ``blob:``, an attachment id, a bare path or file name —
#: is what a chat app's model invents for an image pasted into the chat, which
#: reached it as vision input with no URL and no bytes.
_WEB_SCHEMES = ("https://", "http://")


def refuse_non_web_url(url: str) -> None:
    """Refuse a value that is not a web link at all, before any DB work or egress.

    Its own code, not ``private_address``: that one says "not a URL Postory
    will fetch — use a public one", which sent models to retry the same
    invented ``sandbox:`` path or to tell the user the image was attached. This
    looks only at the string's shape, so it tells a prober nothing an SSRF
    check would; ``http://`` and every SSRF case still go to
    :func:`_unfetchable` inside :func:`fetch_media`. Never echoes the value.
    """
    if not (url or "").strip().lower().startswith(_WEB_SCHEMES):
        raise McpFailure(
            "That is not a web link. Files pasted or attached in an AI chat, "
            "and paths on a computer, cannot be read from a URL.",
            code="not_a_web_url", message_id="not_a_web_url",
            hint="For a file in this chat call attach_media_from_chat (it takes "
            "the chat's files or shows an upload card), for a file your own shell "
            "can open upload_media; this tool needs a "
            "public https:// link to the file itself.",
            hint_id="file_not_url",
        )


def _unreachable() -> McpFailure:
    return McpFailure(
        "Postory could not download that URL.",
        code="unreachable_url",
        hint="Check the link opens in a browser with no login.",
    )


# --------------------------------------------------------------------------- #
# The per-hop veto
# --------------------------------------------------------------------------- #
def _is_ip_literal(hostname: str) -> bool:
    try:
        ipaddress.ip_address(hostname.strip("[]"))
    except ValueError:
        return False
    return True


def hop_is_public_https(url: str) -> bool:
    """https, no userinfo, a real hostname, port 443 or none.

    Applied by the guard to the initial URL and to every redirect target, so
    none of these can be gained by bouncing.
    """
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    if parsed.scheme != "https":
        return False
    if parsed.username or parsed.password:
        return False
    hostname = parsed.hostname
    if not hostname or "." not in hostname or _is_ip_literal(hostname):
        return False
    try:
        port = parsed.port
    except ValueError:
        # A non-numeric port in the authority.
        return False
    return port in (None, 443)


# --------------------------------------------------------------------------- #
# The fetch
# --------------------------------------------------------------------------- #
def _declared_size(response: httpx.Response) -> Optional[int]:
    try:
        return int(response.headers["content-length"])
    except (KeyError, TypeError, ValueError):
        return None


def fetch_media(
    url: str, *, video_max_bytes: int, admit: Optional[Admit] = None, deadline_s: float = TOTAL_DEADLINE_S,
    audio_max_bytes: int = 0,
) -> Union[Fetched, FetchedVideo]:
    """Download ``url`` and return the image or video it really is.

    An image comes back as :class:`Fetched` (bytes in memory, ≤ 8 MB); an
    MP4/MOV as :class:`FetchedVideo` (a temp file, ≤ ``video_max_bytes``) that
    the caller must ``close()``. An MP3/M4A/WAV/OGG comes back as a ``FetchedAudio``
    (spooled like a video, ≤ ``audio_max_bytes``) for a caller that takes audio; with
    ``audio_max_bytes`` 0 (the default) audio is refused ``unsupported_media_type``.
    ``deadline_s``: the whole fetch's wall clock, longer only for a worker's
    job (``generation_media``), which no tool timeout bounds.

    Raises :class:`McpFailure` with one of ``private_address``,
    ``unreachable_url``, ``too_large`` (a :class:`MediaTooLarge` carrying the
    bytes seen, for a video or a pre-sniff ``Content-Length``),
    ``unsupported_media_type``, ``not_an_image`` or ``storage_unavailable``;
    whatever ``admit`` raises passes through unchanged. Never echoes the URL.
    """
    ceiling = max(MAX_IMAGE_SIZE, video_max_bytes, audio_max_bytes)
    phase = "open"
    pin = DnsPin()
    try:
        with httpx.Client(
            timeout=TIMEOUT,
            follow_redirects=False,
            headers=HEADERS,
            transport=pinned_transport_sync(pin),
        ) as client, safe_stream_sync(
            client,
            url,
            max_redirects=MAX_REDIRECTS,
            pin=pin,
            max_bytes=ceiling,
            hop_check=hop_is_public_https,
            response_check=lambda response: reject_non_media(response, audio=audio_max_bytes > 0),
            deadline_s=deadline_s,
            reject_encoded=True,
        ) as stream:
            response = stream.response
            if response.status_code >= 400 or response.is_redirect:
                # ``is_redirect`` here means the redirect budget ran out.
                raise _unreachable()
            phase = "sniff"
            chunks = stream.iter_bytes()
            prefix = read_prefix(chunks)
            if not prefix:
                raise _unreachable()
            sniffed = sniff_format(prefix)
            if sniffed is None:  # the bytes decide: a page whatever its header said, else no file we take
                audio = audio_max_bytes > 0
                raise web_page(audio) if _is_html(prefix) else not_an_image(audio=audio)
            declared = _declared_size(response)

            if sniffed == "VIDEO":
                mime, _ext = video_mime(prefix)
                if admit is not None:
                    admit("video", mime, declared)
                if declared is not None and declared > video_max_bytes:
                    raise video_too_large(video_max_bytes, declared)
                phase = "video"
                return spool_video(prefix, chunks, video_max_bytes)
            if sniffed == "AUDIO":
                if admit is not None:
                    admit("audio", audio_mime(prefix)[0], declared)
                if audio_max_bytes <= 0:
                    raise audio_not_taken()
                if declared is not None and declared > audio_max_bytes:
                    raise audio_too_large(audio_max_bytes, declared)
                phase = "audio"
                return spool_audio(prefix, chunks, audio_max_bytes)

            if admit is not None:
                admit("image", MIME_BY_FORMAT[sniffed][0], declared)
            if declared is not None and declared > MAX_IMAGE_SIZE:
                raise image_too_large()
            phase = "image"
            return read_image(prefix, chunks, sniffed)
    except ResponseTooLargeError as exc:
        # Checked before ValueError: it is a subclass of it.
        if phase == "open":
            raise file_too_large(ceiling) from exc
        if phase == "video":
            raise video_too_large(video_max_bytes, exc.limit + 1) from exc
        if phase == "audio":
            raise audio_too_large(audio_max_bytes, exc.limit + 1) from exc
        raise image_too_large() from exc
    except UnsupportedContentEncodingError as exc:
        raise _unreachable() from exc
    except ValueError as exc:
        # The remaining ValueError url_safety raises is "this URL, or a hop, is
        # not safe to fetch" — from the SSRF core or from our hop_check.
        raise _unfetchable() from exc
    except httpx.TimeoutException as exc:
        if phase in ("video", "audio"):
            raise video_too_slow(deadline_s, "audio file" if phase == "audio" else "video") from exc
        raise _unreachable() from exc
    except httpx.HTTPError as exc:
        raise _unreachable() from exc


# --------------------------------------------------------------------------- #
# A document
# --------------------------------------------------------------------------- #
def _document_mime(prefix: bytes, url: str) -> Optional[str]:
    """What a document's first bytes are: a PDF, a DOCX (a zip; ``documents.extract`` reads its parts), or text
    (UTF-8 and not a web page) — Markdown by the link's path, else plain. None: no document we read."""
    from app.services.chat_attachments.documents import DOCUMENT_EXTENSIONS

    if prefix.startswith(b"%PDF-"):
        return "application/pdf"
    if prefix.startswith(b"PK\x03\x04"):
        return next(m for m, ext in DOCUMENT_EXTENSIONS.items() if ext == "docx")
    if _is_html(prefix) or b"\x00" in prefix:
        return None
    try:
        prefix.decode("utf-8")
    except UnicodeDecodeError as exc:
        if exc.start < len(prefix) - 3:  # a cut multi-byte character at the end is still text
            return None
    return "text/markdown" if urlparse(url).path.lower().endswith((".md", ".markdown")) else "text/plain"


def fetch_document(url: str, *, deadline_s: float = TOTAL_DEADLINE_S) -> tuple[bytes, str]:
    """Download the PDF, DOCX or text file at ``url`` under the same guard as :func:`fetch_media` (public https
    hops only, DNS pinned, the body capped at ``documents.MAX_DOCUMENT_SIZE``): ``(its bytes, its type)``.
    Raises :class:`McpFailure` ``private_address``, ``unreachable_url``, ``too_large`` or
    ``unsupported_media_type``. Never echoes the URL."""
    from app.services.chat_attachments.documents import MAX_DOCUMENT_SIZE

    pin = DnsPin()
    try:
        with httpx.Client(
            timeout=TIMEOUT, follow_redirects=False, headers=HEADERS, transport=pinned_transport_sync(pin),
        ) as client, safe_stream_sync(
            client, url, max_redirects=MAX_REDIRECTS, pin=pin, max_bytes=MAX_DOCUMENT_SIZE,
            hop_check=hop_is_public_https, deadline_s=deadline_s, reject_encoded=True,
        ) as stream:
            response = stream.response
            if response.status_code >= 400 or response.is_redirect:
                raise _unreachable()
            declared = _declared_size(response)
            if declared is not None and declared > MAX_DOCUMENT_SIZE:
                raise McpFailure("That document is larger than 10 MB.", code="too_large")
            data = b"".join(stream.iter_bytes())
    except ResponseTooLargeError as exc:
        raise McpFailure("That document is larger than 10 MB.", code="too_large") from exc
    except UnsupportedContentEncodingError as exc:
        raise _unreachable() from exc
    except ValueError as exc:
        raise _unfetchable() from exc
    except httpx.HTTPError as exc:
        raise _unreachable() from exc
    if not data:
        raise _unreachable()
    mime = _document_mime(data[:4096], url)
    if mime is None:
        raise McpFailure("That link is not a PDF, DOCX, TXT or Markdown document.", code="unsupported_media_type")
    return data, mime
