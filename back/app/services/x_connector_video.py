"""Which of X's video renditions we hand a browser.

Split out of `x_connector_tweet_parser` (already over the 500-line cap) rather
than grown into it — the same call `x_connector_author` made. One concept:
X publishes a ladder of mp4 renditions per video and exactly one of them
belongs in an inline `<video>`.
"""

import re
from typing import Optional

#: Largest dimension we will hand an inline `<video>`. 1080p.
INLINE_MAX_DIMENSION = 1920

#: X encodes the rendition's pixel size in the path:
#: `/amplify_video/<id>/vid/avc1/1280x720/<hash>.mp4`.
_DIMENSIONS_RE = re.compile(r"/(\d{2,5})x(\d{2,5})/")


def _max_dimension(url: str) -> Optional[int]:
    """The rendition's larger side from its URL path, or None if unlabelled."""
    match = _DIMENSIONS_RE.search(url or "")
    if not match:
        return None
    try:
        return max(int(match.group(1)), int(match.group(2)))
    except ValueError:  # pragma: no cover - the regex already pins digits
        return None


def playable_variant(variants) -> Optional[str]:
    """The mp4 URL to store for one media entity, or None when there is none.

    NOT the highest bitrate. X's ladder ends in the author's *master*
    rendition, and for a 4K upload that master is tens to hundreds of MB per
    clip. So: the highest bitrate **at or below 1080p**, which is the
    rendition X's own web client serves — faster to start, and two orders of
    magnitude less bandwidth per view.

    **This is not why X videos would not play on the Data page.** That was the
    CDN refusing any media request whose `Referer` is our origin (403), fixed at
    the document level in
    `front/src/app/[lang]/(protected)/accounts/[connectionId]/data/layout.tsx`. The 4K
    files were a red herring: each served a clean 206 with a front-loaded `moov`,
    and a 150 MB 4K H.264 plays fine in Chrome once the request carries no
    Referer. Do not let a future reader re-derive the wrong cause from this
    function's existence.

    A variant whose URL carries no dimensions is treated as eligible (we cannot
    prove it is oversized, and the alternative is dropping a playable source).
    When *every* variant is above the cap the lowest-bitrate one wins — an
    oversized small file beats an oversized huge one, and returning None would
    lose the video entirely.
    """
    mp4s = [
        v
        for v in (variants or [])
        if isinstance(v, dict)
        and v.get("content_type") == "video/mp4"
        and v.get("url")
    ]
    if not mp4s:
        return None

    def bitrate(variant: dict) -> int:
        try:
            return int(variant.get("bitrate") or 0)
        except (TypeError, ValueError):
            return 0

    eligible = [
        v
        for v in mp4s
        if (_max_dimension(v["url"]) or 0) <= INLINE_MAX_DIMENSION
    ]
    if eligible:
        return max(eligible, key=bitrate)["url"]
    return min(mp4s, key=bitrate)["url"]
