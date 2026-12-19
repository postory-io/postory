"""What a YouTube link is, by its parsed host and path (never a text match on the URL).

YouTube's pages are never fetched (YouTube API Services Developer Policies III.E.6: no
scraping): a video is read through the Gemini API
(``link_tools/youtube.py``) and titled by the public oEmbed endpoint. This module is the
one answer to "is this YouTube" for the link reader, the link preview and the guarded
fetchers (``url_safety.fetchers``), which refuse such a hop.
"""

from __future__ import annotations

import re
from urllib.parse import SplitResult, parse_qs, urlsplit

_HOSTS = ("youtube.com", "youtu.be", "youtube-nocookie.com")
#: The feed a channel publishes for feed readers (RSS feeds, ``services/feeds``): not a page.
_FEED_PATH = "/feeds/videos.xml"
#: First path segments that carry a video id as the next one.
_ID_SEGMENTS = frozenset({"shorts", "embed", "v", "live"})
_SCHEME_RE = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://")
_VIDEO_ID_RE = re.compile(r"[A-Za-z0-9_-]{11}(?![A-Za-z0-9_-])")


def _split(url: str) -> SplitResult | None:
    url = (url or "").strip()
    try:
        parts = urlsplit(url if _SCHEME_RE.match(url) else f"https://{url}")
        return parts if parts.hostname else None
    except ValueError:
        return None


def _host(parts: SplitResult) -> str:
    return (parts.hostname or "").rstrip(".").lower()


def is_youtube_host(host: str | None) -> bool:
    """``host`` is YouTube's or a subdomain of it (www., m., music.)."""
    host = (host or "").rstrip(".").lower()
    return any(host == known or host.endswith(f".{known}") for known in _HOSTS)


def is_youtube_url(url: str) -> bool:
    parts = _split(url)
    return parts is not None and is_youtube_host(parts.hostname)


def is_youtube_page(url: str) -> bool:
    """A YouTube address our servers never GET: any but a channel's published feed."""
    parts = _split(url)
    return parts is not None and is_youtube_host(parts.hostname) and parts.path != _FEED_PATH


def youtube_video_id(url: str) -> str | None:
    """The 11-character id of the one video ``url`` links to, else None (another host, a
    channel, a playlist, a search, a link with no whole id)."""
    parts = _split(url)
    if parts is None or not is_youtube_host(parts.hostname):
        return None
    path = [segment for segment in parts.path.split("/") if segment]
    if _host(parts) == "youtu.be" or _host(parts).endswith(".youtu.be"):
        value = path[0] if path else ""
    elif path and path[0] == "watch":
        value = (parse_qs(parts.query).get("v") or [""])[0]
    elif len(path) > 1 and path[0] in _ID_SEGMENTS:
        value = path[1]
    else:
        return None
    match = _VIDEO_ID_RE.match(value)
    return match.group(0) if match else None
