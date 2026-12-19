"""Bluesky rich-text facet helpers: hashtags, links, and mentions.

Bluesky does NOT auto-linkify text server-side. A URL stays plain,
non-clickable text and an @mention neither links nor notifies the user
unless the post record carries the matching richtext facet. Facet ranges
are indexed as UTF-8 byte offsets, per the AT Protocol spec:
https://docs.bsky.app/docs/advanced-guides/post-richtext

Link + mention detection mirrors the official ``@atproto/api`` client
(``RichText.detectFacets`` in ``rich-text/detection.ts`` / ``util.ts``) so
published posts linkify and notify the same way the Bluesky app does.
"""

from __future__ import annotations

import asyncio
import re

from app.services.bluesky import identity

# Regexes ported from @atproto/api rich-text/util.ts.
# Hashtag detection keeps the pre-existing, intentionally simple behavior.
_TAG_SPLIT_RE = r"(#\w+?\b)"
_MENTION_RE = re.compile(r"(^|\s|\()(@)([a-zA-Z0-9.-]+)(\b)")
_URL_RE = re.compile(
    r"(^|\s|\()((https?://\S+)|((?P<domain>[a-z][a-z0-9]*(\.[a-z0-9]+)+)\S*))",
    re.IGNORECASE | re.MULTILINE,
)
_TRAILING_URL_PUNCT_RE = re.compile(r"[.,;:!?]$")

# Curated TLD set gating bare-domain links/mentions (the official client
# validates the last label against IANA's TLD list). Covers common gTLDs and
# every 2-letter ccTLD — enough for real-world links; https?:// URLs are
# always detected regardless of this set.
_TLDS = frozenset(
    (
        # common gTLDs
        "com net org info biz gov edu mil int name pro aero coop museum jobs "
        "mobi tel travel asia cat post xxx "
        # popular new gTLDs
        "app dev page io ai co so gg sh me tv cc xyz online site store tech "
        "blog news email cloud space world life live love link click media "
        "video studio design agency digital software network systems solutions "
        "team work fun run wtf lol gay games game shop community social fyi "
        "zone city global one today wiki ninja guru rocks cool best top vip "
        "plus gold photo photos pics gallery art music show chat "
        # 2-letter ccTLDs (ISO 3166-1 alpha-2)
        "ac ad ae af ag al am ao aq ar as at au aw ax az ba bb bd be bf bg bh "
        "bi bj bm bn bo br bs bt bw by bz ca cd cf cg ch ci ck cl cm cn cr cu "
        "cv cw cx cy cz de dj dk dm do dz ec ee eg er es et eu fi fj fk fm fo "
        "fr ga ge gf gh gi gl gm gn gp gq gr gs gt gu gw gy hk hm hn hr ht hu "
        "id ie il im in iq ir it je jm jo jp ke kg kh ki km kn kp kr kw ky kz "
        "la lb lc li lk lr ls lt lu lv ly ma mc md mg mh mk ml mm mn mo mp mq "
        "mr ms mt mu mv mw mx my mz na nc ne nf ng ni nl no np nr nu nz om pa "
        "pe pf pg ph pk pl pm pn pr ps pt pw py qa re ro rs ru rw sa sb sc sd "
        "se sg si sk sl sm sn sr ss st su sv sx sy sz tc td tf tg th tj tk tl "
        "tm tn tr tt tw tz ua ug uk us uy uz va vc ve vg vi vn vu wf ws ye yt "
        "za zm zw"
    ).split()
)


def _is_valid_domain(domain: str) -> bool:
    """True if the domain's last label is a known TLD."""
    return domain.rsplit(".", 1)[-1].lower() in _TLDS


def _byte_offset(text: str, char_index: int) -> int:
    """UTF-8 byte offset of a character index (atproto indexes facets in bytes)."""
    return len(text[:char_index].encode("utf-8"))


def _hashtag_facets(text: str) -> list:
    """Extract hashtag facets (unchanged legacy behavior)."""
    parts = re.split(_TAG_SPLIT_RE, text)
    start_idx = len(parts[0].encode())
    out = []
    for hashtag, plaintext in zip(parts[1::2], parts[2::2]):
        taglen, textlen = len(hashtag.encode()), len(plaintext.encode())
        out.append(
            {
                "index": {"byteStart": start_idx, "byteEnd": start_idx + taglen},
                "features": [
                    {"$type": "app.bsky.richtext.facet#tag", "tag": hashtag[1:]}
                ],
            }
        )
        start_idx += taglen + textlen
    return out


def _link_facets(text: str) -> list:
    """Detect http(s) URLs and bare domains; mirror the official client's URI
    normalization (prepend https:// for bare domains, strip trailing punctuation
    while keeping the visible text range in sync)."""
    out = []
    for m in _URL_RE.finditer(text):
        matched = m.group(2)
        start, end = m.start(2), m.end(2)
        if matched.startswith("http"):
            uri = matched
        else:
            domain = m.group("domain")
            if not domain or not _is_valid_domain(domain):
                continue
            uri = "https://" + matched
        # Strip trailing sentence punctuation, then a dangling ')'.
        if _TRAILING_URL_PUNCT_RE.search(uri):
            uri, end = uri[:-1], end - 1
        if uri.endswith(")") and "(" not in uri:
            uri, end = uri[:-1], end - 1
        out.append(
            {
                "index": {
                    "byteStart": _byte_offset(text, start),
                    "byteEnd": _byte_offset(text, end),
                },
                "features": [{"$type": "app.bsky.richtext.facet#link", "uri": uri}],
            }
        )
    return out


def _mention_spans(text: str) -> list:
    """Candidate @mentions as (byteStart, byteEnd, handle). Handle body must be a
    valid domain (or a .test handle); DID resolution happens separately."""
    spans = []
    for m in _MENTION_RE.finditer(text):
        handle = m.group(3)
        if not (_is_valid_domain(handle) or handle.endswith(".test")):
            continue
        start = m.start(3) - 1  # include the leading '@'
        spans.append((_byte_offset(text, start), _byte_offset(text, m.end(3)), handle))
    return spans


def _dedupe_sorted(facets: list) -> list:
    """Sort by byteStart with no overlapping ranges; on overlap prefer the more
    specific facet (mention/link) over a hashtag."""

    def priority(f: dict) -> int:
        return 0 if f["features"][0]["$type"].endswith("#tag") else 1

    # Higher priority claims its range first; ties broken by position.
    accepted: list = []
    for f in sorted(facets, key=lambda f: (-priority(f), f["index"]["byteStart"])):
        s, e = f["index"]["byteStart"], f["index"]["byteEnd"]
        if any(
            s < a["index"]["byteEnd"] and a["index"]["byteStart"] < e for a in accepted
        ):
            continue
        accepted.append(f)
    accepted.sort(key=lambda f: f["index"]["byteStart"])
    return accepted


def extract_facets(text: str) -> list:
    """Hashtag + link facets (pure, no network). Byte offsets are UTF-8."""
    return _dedupe_sorted(_hashtag_facets(text) + _link_facets(text))


async def build_facets(text: str) -> list:
    """All facets — hashtags, links, and resolved @mentions — sorted by byteStart
    with no overlaps. Mention handles are resolved to DIDs off the event loop via
    ``asyncio.to_thread``; mentions that don't resolve are silently dropped."""
    facets = _hashtag_facets(text) + _link_facets(text)
    spans = _mention_spans(text)
    if spans:
        dids = await asyncio.gather(
            *(asyncio.to_thread(identity.resolve_handle, h) for _, _, h in spans),
            return_exceptions=True,
        )
        for (bstart, bend, _handle), did in zip(spans, dids):
            if not isinstance(did, str) or not did:
                continue  # unresolved or errored -> drop mention
            facets.append(
                {
                    "index": {"byteStart": bstart, "byteEnd": bend},
                    "features": [
                        {"$type": "app.bsky.richtext.facet#mention", "did": did}
                    ],
                }
            )
    return _dedupe_sorted(facets)
