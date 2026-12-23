"""How long a post is, counted the way each platform counts it — the one counter.

* **X** counts weighted characters (twitter-text v3, the rule X's own composer
  and API apply): text is NFC-normalised; a link — with or without ``https://``,
  any domain on X's TLD list (``x_tlds.txt``) — is 23 whatever its length; an
  emoji (a whole ZWJ/skin-tone/flag sequence) is 2; a code point in
  U+0000-U+10FF (Latin, Cyrillic, Greek, Arabic, Hebrew, Georgian...) or in
  three General Punctuation ranges (spaces, dashes, quotes, primes) is 1;
  everything else (CJK, Hangul, most symbols — '…', '•', '→') is 2. Free
  accounts get 280; Premium 25,000. Premium shows as ``verified_type``
  blue/business/government, but Premium Basic gives long posts with no
  checkmark (``verified_type`` "none"): only X's ``subscription_type``
  (Basic/Premium/PremiumPlus, "None" when free — read at connect with the
  account's own token) tells it. So we *refuse* past 280 only for an account
  X told us is free (:func:`publish_limit`); an account whose subscription we
  have not read yet keeps 25,000 there, and only advice (:func:`account_limit`)
  assumes 280 for it.
* **Threads** counts characters (code points), 500 per post.
* **Bluesky** counts graphemes, 300 per post (``bluesky.core.grapheme_len``).
* **Mastodon** counts graphemes too, a link with ``http(s)://`` as its server's
  ``characters_reserved_per_url`` (23) and ``@user@server`` as ``@user``
  (:func:`mastodon_length`), up to the server's own limit.
* **LinkedIn** counts UTF-16 code units, 3,000 per post (its composer, measured
  11-21: an emoji is 2 or more — 👍 2, a family ZWJ emoji 8 —, a math-bold
  letter 2, a line break 1).
* **Instagram** 2,200 (a caption), **Facebook** 63,206, counted as characters.

Callers: MCP draft part lengths (the parked ``check_post`` and writing brief too), Studio's char-limit check
(``agents/tools/post_limits.check_char_violation``),
draft validation's over-280 warning and the X delivery ceiling (``post_delivery_validation``).
"""

from __future__ import annotations

import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

import regex

from app.services.networks.bluesky import PROVIDER as _BLUESKY
from app.services.networks.facebook import PROVIDER as _FACEBOOK
from app.services.networks.instagram import PROVIDER as _INSTAGRAM
from app.services.networks.linkedin import PROVIDER as _LINKEDIN
from app.services.networks.threads import PROVIDER as _THREADS
from app.services.networks.x import PROVIDER as _X

#: Weighted length of every X link (twitter-text ``transformedURLLength``).
X_URL_WEIGHT = 23
#: The networks' limits are their providers' (``services/networks``); these
#: names stay for their importers.
X_FREE_LIMIT = _X.text.limit
X_PREMIUM_LIMIT = _X.text.premium_limit
THREADS_LIMIT = _THREADS.text.limit
BLUESKY_LIMIT = _BLUESKY.text.limit
LINKEDIN_LIMIT = _LINKEDIN.text.limit
INSTAGRAM_LIMIT = _INSTAGRAM.text.limit
FACEBOOK_LIMIT = _FACEBOOK.text.limit
#: verified_type values X reports for a paid (long-post) account.
X_PAID_TYPES = {"blue", "business", "government"}
#: subscription_type values (lower-cased) of a paid X account; "none" is free.
X_PAID_SUBSCRIPTIONS = {"basic", "premium", "premiumplus"}

#: Code point ranges X weighs 1 (twitter-text v3 ``ranges``); the rest weigh 2.
_LIGHT = ((0x0000, 0x10FF), (0x2000, 0x200D), (0x2010, 0x201F), (0x2032, 0x2037))

_LATIN_ACCENTS = (
    "\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u00ff\u0100-\u024f\u0253\u0254\u0256\u0257"
    "\u0259\u025b\u0263\u0268\u026f\u0272\u0289\u028b\u02bb\u0300-\u036f\u1e00-\u1eff"
)
_CYRILLIC = "\u0400-\u04ff"
_PATH_CHARS = f"a-z0-9{_CYRILLIC}{_LATIN_ACCENTS}!*';:=+,.$/%#\\[\\]\\-\u2013_~&|@"
_PATH_END = f"a-z0-9{_CYRILLIC}{_LATIN_ACCENTS}+\\-=_#/"
#: A balanced ``(...)`` inside a path (Wikipedia links) stays part of the link.
_PAREN = f"\\([{_PATH_CHARS}]*\\)"
_QUERY_CHARS = "a-z0-9!?*'();:&=+$/%#\\[\\]\\-_.,~|@"
_QUERY_END = "a-z0-9\\-_&=#/"

_EMOJI = regex.compile(
    r"\p{Extended_Pictographic}|\p{Regional_Indicator}{2}|[0-9#*]\uFE0F?\u20E3"
)


@lru_cache(maxsize=1)
def _tld() -> str:
    lines = [
        line.split()
        for line in (Path(__file__).with_name("x_tlds.txt")).read_text("utf-8").splitlines()
        if line and not line.startswith("#")
    ]
    tlds = "|".join(sorted({t for line in lines for t in line}, key=len, reverse=True))
    return f"(?:{tlds}|xn--[\\-0-9a-z]+)(?=[^0-9a-z@+\\-]|$)"


@lru_cache(maxsize=1)
def _url_re() -> "regex.Pattern":
    tld = _tld()
    return regex.compile(
        r"(?<![a-z0-9@＠$#＃])"
        r"(?:"
        rf"https?://(?:[\w\-]+\.)+{tld}"
        rf"|(?<![\-_./])(?:[\-a-z0-9{_LATIN_ACCENTS}]+\.)+{tld}(?![.\w+-]*@)"
        r")"
        r"(?::\d+)?"
        rf"(?:/(?:(?:[{_PATH_CHARS}]|{_PAREN})*(?:[{_PATH_END}]|{_PAREN}))?)?"
        rf"(?:\?[{_QUERY_CHARS}]*[{_QUERY_END}])?",
        regex.IGNORECASE,
    )


def x_links(text: str) -> list[str]:
    """The spans X turns into links (each weighs 23)."""
    return [m.group(0) for m in x_link_matches(_normalise(text))]


def x_link_matches(text: str) -> list["regex.Match"]:
    """X's link matches in ``text`` as given (NFC-normalise it first), with their
    positions: also the turn's schemeless source links (``link_tools.shared.extract_url``)."""
    if "." not in text:
        return []
    return list(_url_re().finditer(text))


def _normalise(text: str) -> str:
    return unicodedata.normalize("NFC", text).replace("\r\n", "\n").replace("\r", "\n")


def _code_point_weight(ch: str) -> int:
    cp = ord(ch)
    return 1 if any(lo <= cp <= hi for lo, hi in _LIGHT) else 2


def _plain_weight(chunk: str) -> int:
    total = 0
    for cluster in regex.findall(r"\X", chunk):
        if _EMOJI.search(cluster):
            total += 2
        else:
            total += sum(_code_point_weight(ch) for ch in cluster)
    return total


def x_weighted_length(text: str) -> int:
    """X's weighted length of ``text`` (twitter-text v3 ``weightedLength``)."""
    norm = _normalise(text or "")
    if "." not in norm:
        return _plain_weight(norm)
    total, pos = 0, 0
    for match in _url_re().finditer(norm):
        total += _plain_weight(norm[pos:match.start()]) + X_URL_WEIGHT
        pos = match.end()
    return total + _plain_weight(norm[pos:])


#: What a server takes for a link when it names no ``characters_reserved_per_url`` of its own.
MASTODON_URL_CHARS = 23
#: Mastodon's ``Extractor::MAX_DOMAIN_LENGTH`` and longest link: past them the text counts as written.
_MASTODON_MAX_DOMAIN = 253
_MASTODON_MAX_URL = 4096
_USERNAME = r"[a-z0-9_]+(?:[.\-]+[a-z0-9_]+)*"
_HOST_LABEL = r"[\p{L}\p{M}\p{Nd}\p{Pc}]+"
#: ``Account::MENTION_RE`` with a server named, and what makes ``Extractor`` drop one: what follows it.
_MASTODON_MENTION = regex.compile(
    rf"(?<![=/\w])@({_USERNAME})@({_HOST_LABEL}(?:[.\-]+{_HOST_LABEL})*)", regex.IGNORECASE)
_NOT_AFTER_MENTION = regex.compile(rf"[@＠{_LATIN_ACCENTS}]|://", regex.IGNORECASE)


@lru_cache(maxsize=1)
def _mastodon_url_re() -> "regex.Pattern":
    """Mastodon's ``valid_url`` (``config/initializers/twitter_regex.rb``) with the scheme required, as its
    ``StatusLengthValidator`` reads it: X's domains, any character in the path but a space and a few signs."""
    path = r"[^\p{White_Space}<>()?]"
    paren = rf"\({path}+\)"
    path_end = r"[^\p{White_Space}()?!*\"'「」<>;:=,.$%\[\]~&|@]"
    uchars = r"\u00A0-\uD7FF\uF900-\uFDCF\uFDF0-\uFFEF\U00010000-\U000EFFFD"
    return regex.compile(
        rf"(?<![a-z0-9@＠$#＃])https?://(?:[\w\-]+\.)+{_tld()}(?::\d+)?"
        rf"(?:/(?:(?:{path}|{paren})*(?:{path_end}|{paren}))?)?"
        rf"(?:\?[a-z0-9!?*'();:&=+$/%#\[\]\-_.,~|@^{uchars}]*[a-z0-9_&=#/\-{uchars}])?",
        regex.IGNORECASE,
    )


def mastodon_length(text: str, url_chars: int = MASTODON_URL_CHARS) -> int:
    """``text``'s length as a Mastodon server counts it (``StatusLengthValidator``)."""
    text = text or ""
    out, pos = [], 0
    urls = [m.span() for m in _mastodon_url_re().finditer(text)] if "://" in text else []
    spans = [(start, end, "x" * url_chars) for start, end in urls if end - start <= _MASTODON_MAX_URL]
    if "@" in text:
        spans += [(m.start(), m.end(), f"@{m[1]}") for m in _MASTODON_MENTION.finditer(text)
                  if len(m[2]) <= _MASTODON_MAX_DOMAIN and not _NOT_AFTER_MENTION.match(text, m.end())
                  and not any(start < m.end() and m.start() < end for start, end in urls)]
    for start, end, counted in sorted(spans):
        out += [text[pos:start], counted]
        pos = end
    return grapheme_length("".join([*out, text[pos:]]))


def mastodon_url_chars(account: Any) -> int:
    """What the account's own server counts a link as."""
    from app.services.networks.mastodon import instance_number

    return instance_number(account, "characters_reserved_per_url") or MASTODON_URL_CHARS


def grapheme_length(text: str) -> int:
    return len(regex.findall(r"\X", text or ""))


def utf16_length(text: str) -> int:
    """``text``'s length in UTF-16 code units (JS ``string.length``; a lone surrogate is 1)."""
    return len((text or "").encode("utf-16-le", "surrogatepass")) // 2


def _registry_counting(platform: Optional[str]) -> str:
    """Use the registered counter, with code points for a legacy unknown platform."""
    from app.services.networks.registry import PROVIDERS

    provider = PROVIDERS.get(platform or "")
    return provider.text.counting if provider is not None else "code_points"


def post_length(platform: Optional[str], text: str, account: Any = None) -> int:
    """``text``'s length as ``platform`` counts it (its provider's ``text.counting``);
    ``account``: the connection it goes to, whose Mastodon server says what a link counts as."""
    counting = _registry_counting(platform)
    if counting == "x_weighted":
        return x_weighted_length(text)
    if counting == "graphemes":
        return grapheme_length(text)
    if counting == "mastodon_weighted":
        return mastodon_length(text, mastodon_url_chars(account))
    if counting == "utf16":
        return utf16_length(text)
    return len(text or "")


def is_x_premium(verified_type: Optional[str], subscription_type: Optional[str] = None) -> bool:
    """X lets this account post past 280: a paid badge or a paid subscription."""
    return ((verified_type or "").lower() in X_PAID_TYPES
            or (subscription_type or "").lower() in X_PAID_SUBSCRIPTIONS)


def is_x_known_free(verified_type: Optional[str], subscription_type: Optional[str]) -> bool:
    """X told us this account has no subscription (and it carries no paid badge)."""
    return (subscription_type or "").lower() == "none" and not is_x_premium(verified_type)


def account_limit(
    platform: Optional[str],
    verified_type: Optional[str] = None,
    subscription_type: Optional[str] = None,
) -> int:
    """The limit to write for: X 280 unless the account is known paid (25,000),
    Threads 500, Bluesky 300, LinkedIn 3,000, Instagram 2,200, Facebook 63,206.
    Advice — what we refuse is :func:`publish_limit`."""
    from app.services.networks.registry import PROVIDERS

    provider = PROVIDERS.get(platform or "")
    tier = {"verified_type": verified_type, "subscription_type": subscription_type}
    return provider.text.advise_limit(tier) if provider else X_FREE_LIMIT


def connection_limit(connection: Any) -> int:
    """:func:`account_limit` of a ``SocialConnection``, a Mastodon account's its own server's (500 is a server's
    default only): the one limit the card's Fit, the chat's split and its shortening measure."""
    from app.services.networks.registry import PROVIDERS

    provider = PROVIDERS.get(connection.platform or "")
    return provider.text.advise_limit(connection) if provider else account_limit(connection.platform)


def publish_limit(
    platform: Optional[str],
    verified_type: Optional[str] = None,
    subscription_type: Optional[str] = None,
) -> int:
    """The limit a delivery is refused past: X 280 only for an account X told us
    is free, else 25,000 (an unread subscription may be Premium Basic, whose long
    posts X accepts); the other platforms as :func:`account_limit`."""
    from app.services.networks.registry import PROVIDERS

    provider = PROVIDERS.get(platform or "")
    tier = {"verified_type": verified_type, "subscription_type": subscription_type}
    return provider.text.publish_limit(tier) if provider else X_FREE_LIMIT


#: What a writer needs to know about each counting algorithm.
_COUNTING_NOTES = {
    "x_weighted": f"X weighted count: any link {X_URL_WEIGHT}, an emoji 2, CJK and symbols like '…' '•' '→' 2, "
                  "Latin/Cyrillic letters, digits, spaces and newlines 1.",
    "code_points": "Characters are Unicode code points. A link counts in full.",
    "graphemes": "Text counts in graphemes: an emoji is 1 and a link counts in full.",
    "mastodon_weighted": f"Text counts in graphemes: an emoji is 1, a link with https:// {MASTODON_URL_CHARS} whatever its "
                "length (a bare domain counts in full), @user@server only as @user; a content warning counts too.",
    "utf16": "Text counts in UTF-16 units: an emoji 2 or more, a Unicode-styled (math-bold) letter 2, "
             "plain letters, spaces and newlines 1.",
}


def counting_note(platform: Optional[str]) -> str:
    from app.services.networks.registry import PROVIDERS

    provider = PROVIDERS.get(platform or "")
    return _COUNTING_NOTES[provider.text.counting if provider else "code_points"]


__all__ = [
    "BLUESKY_LIMIT",
    "counting_note",
    "FACEBOOK_LIMIT",
    "INSTAGRAM_LIMIT",
    "LINKEDIN_LIMIT",
    "THREADS_LIMIT",
    "X_FREE_LIMIT",
    "X_PREMIUM_LIMIT",
    "account_limit",
    "connection_limit",
    "grapheme_length",
    "is_x_known_free",
    "is_x_premium",
    "mastodon_length",
    "mastodon_url_chars",
    "post_length",
    "publish_limit",
    "utf16_length",
    "x_links",
    "x_weighted_length",
]
