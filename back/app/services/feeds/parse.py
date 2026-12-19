"""A small, defensive RSS 2.0 / RSS 1.0 / Atom parser on lxml.

No new dependency: lxml is already here for untrusted HTML. The XML parser
resolves no entities, loads no DTD and touches no network (no XXE, no external
fetch), refuses huge trees, and recovers from the malformed markup real feeds
ship. Only what the Studio brief and the entries list need is read: the feed's
title and site, and per item its guid, title, link, published time and a
plain-text summary. Links are kept only when they are http(s), and an item's
link loses the known tracking parameters (``utm_*``, ``at_*``, click ids:
:func:`clean_link`) — a draft carries the article's own address, never the feed's
campaign tags. The dedupe key is still read from the link as the feed gave it, so
an item seen before the cleaning is not taken for a new one.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Iterable, Optional
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

from lxml import etree, html as lxml_html

#: Items read from one fetch: the newest of a feed are at its top.
MAX_ENTRIES = 50
TITLE_MAX = 500
SUMMARY_MAX = 2000
GUID_MAX = 1000


class FeedParseError(ValueError):
    """The body is not an RSS or Atom feed (``code`` is ``not_a_feed``)."""

    code = "not_a_feed"


@dataclass(frozen=True)
class ParsedEntry:
    guid_hash: str
    guid: Optional[str]
    title: Optional[str]
    url: Optional[str]
    summary: Optional[str]
    published_at: Optional[datetime]


@dataclass
class ParsedFeed:
    title: Optional[str]
    site_url: Optional[str]
    entries: list[ParsedEntry] = field(default_factory=list)


_SPACE = re.compile(r"\s+")

#: Query parameters that only track a click (campaign tags, ad click ids), by
#: prefix (lower-case) and by exact name. Stripped from an item's link.
_TRACKING_PREFIXES = ("utm_", "at_", "mtm_", "pk_", "hsa_", "_hs", "oly_")
_TRACKING_NAMES = frozenset({
    "fbclid", "gclid", "gclsrc", "dclid", "gbraid", "wbraid", "msclkid", "yclid", "twclid",
    "ttclid", "li_fat_id", "igshid", "mc_cid", "mc_eid", "mkt_tok", "vero_id", "vero_conv",
    "_ga", "_gl", "ncid", "cmpid", "xtor", "s_kwcid", "ref_src", "ref_url", "spm",
})


def clean_link(url: Optional[str]) -> Optional[str]:
    """``url`` without its tracking query parameters (module docstring); every other
    parameter, its order and the fragment are kept. None and '' pass through."""
    if not url:
        return url
    parsed = urlparse(url)
    if not parsed.query:
        return url
    pairs = parse_qsl(parsed.query, keep_blank_values=True)
    kept = [
        (name, value) for name, value in pairs
        if not (name.lower() in _TRACKING_NAMES or name.lower().startswith(_TRACKING_PREFIXES))
    ]
    if len(kept) == len(pairs):
        return url
    return urlunparse(parsed._replace(query=urlencode(kept)))


def _parser() -> etree.XMLParser:
    return etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        dtd_validation=False,
        huge_tree=False,
        recover=True,
        remove_comments=True,
        remove_pis=True,
    )


def _local(element) -> str:
    tag = element.tag
    if not isinstance(tag, str):
        return ""
    return etree.QName(tag).localname.lower()


def _children(element, name: str) -> Iterable:
    return (child for child in element if _local(child) == name)


def _child(element, *names: str):
    for name in names:
        for child in _children(element, name):
            return child
    return None


def _text(element) -> str:
    if element is None:
        return ""
    return _SPACE.sub(" ", "".join(element.itertext())).strip()


def _clip(value: str, limit: int) -> Optional[str]:
    value = value.strip()
    if not value:
        return None
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def plain_text(markup: str) -> str:
    """HTML (an item's description) as one line of plain text."""
    if not markup or not markup.strip():
        return ""
    if "<" not in markup and "&" not in markup:
        return _SPACE.sub(" ", markup).strip()
    try:
        fragment = lxml_html.fragment_fromstring(markup, create_parent="div")
    except (etree.ParserError, ValueError):
        return _SPACE.sub(" ", markup).strip()
    for bad in fragment.xpath(".//script|.//style"):
        bad.drop_tree()
    return _SPACE.sub(" ", fragment.text_content()).strip()


def _http_url(raw: Optional[str], base: Optional[str]) -> Optional[str]:
    value = (raw or "").strip()
    if not value:
        return None
    if base:
        value = urljoin(base, value)
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None
    return value[:2000]


def _date(raw: str) -> Optional[datetime]:
    value = (raw or "").strip()
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)  # RFC 822 (RSS)
    except (TypeError, ValueError, IndexError):
        parsed = None
    if parsed is None:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))  # RFC 3339 (Atom, dc:date)
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def entry_hash(guid: Optional[str], url: Optional[str]) -> Optional[str]:
    """The dedupe key: the guid, else the link. None when the item has neither."""
    key = (guid or "").strip() or (url or "").strip()
    if not key:
        return None
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _entry(guid, title, url, summary, published) -> Optional[ParsedEntry]:
    guid = _clip(guid or "", GUID_MAX)
    digest = entry_hash(guid, url)
    if digest is None:
        return None
    return ParsedEntry(
        guid_hash=digest,
        guid=guid,
        title=_clip(plain_text(title or ""), TITLE_MAX),
        url=clean_link(url),
        summary=_clip(plain_text(summary or ""), SUMMARY_MAX),
        published_at=published,
    )


def _atom_link(element, base: Optional[str]) -> Optional[str]:
    fallback = None
    for link in _children(element, "link"):
        rel = (link.get("rel") or "alternate").strip().lower()
        href = _http_url(link.get("href"), base)
        if href and rel == "alternate":
            return href
        fallback = fallback or (href if rel not in ("self", "enclosure", "replies", "edit") else None)
    return fallback


def _rss_items(container, base: Optional[str]) -> list[ParsedEntry]:
    out = []
    for item in _children(container, "item"):
        link = _http_url(_text(_child(item, "link")), base)
        guid = _text(_child(item, "guid")) or None
        summary_el = _child(item, "encoded", "description")
        published = _date(_text(_child(item, "pubdate", "date", "published", "updated")))
        entry = _entry(guid, _text(_child(item, "title")), link, _text(summary_el), published)
        if entry is not None:
            out.append(entry)
    return out


def parse_feed(body: bytes, *, base_url: Optional[str] = None) -> ParsedFeed:
    """``body`` as a feed. Raises :class:`FeedParseError` when it is not one."""
    if not body or not body.strip():
        raise FeedParseError("empty body")
    try:
        root = etree.fromstring(body, _parser())
    except (etree.XMLSyntaxError, ValueError) as exc:
        raise FeedParseError(str(exc)) from exc
    if root is None:
        raise FeedParseError("no document")
    kind = _local(root)
    if kind == "rss":
        channel = _child(root, "channel")
        if channel is None:
            raise FeedParseError("rss without channel")
        site = _http_url(_text(_child(channel, "link")), base_url)
        feed = ParsedFeed(title=_clip(_text(_child(channel, "title")), 300), site_url=site)
        feed.entries = _rss_items(channel, site or base_url)
    elif kind == "rdf":
        channel = _child(root, "channel")
        site = _http_url(_text(_child(channel, "link")), base_url) if channel is not None else None
        title = _text(_child(channel, "title")) if channel is not None else ""
        feed = ParsedFeed(title=_clip(title, 300), site_url=site)
        feed.entries = _rss_items(root, site or base_url)
    elif kind == "feed":
        site = _atom_link(root, base_url)
        feed = ParsedFeed(title=_clip(_text(_child(root, "title")), 300), site_url=site)
        for item in _children(root, "entry"):
            link = _atom_link(item, site or base_url)
            summary = _child(item, "summary", "content")
            published = _date(_text(_child(item, "published", "updated")))
            entry = _entry(_text(_child(item, "id")) or None, _text(_child(item, "title")), link, _text(summary), published)
            if entry is not None:
                feed.entries.append(entry)
    else:
        raise FeedParseError(f"root element {kind!r}")
    seen: set[str] = set()
    unique = []
    for entry in feed.entries:
        if entry.guid_hash not in seen:
            seen.add(entry.guid_hash)
            unique.append(entry)
    feed.entries = unique[:MAX_ENTRIES]
    return feed
