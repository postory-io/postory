"""One reader for a post or a received reply the user names: an id, or a link.

``common.parse_tweet_id`` reads what decodes on its own: X and Threads digits,
a Bluesky AT-URI, an X status link, a bsky.app link that names the DID. Two
links a Threads or Bluesky user actually has do not decode, and resolve through
Postory's archive of the account instead (the replies under any of the user's
posts, by id or by permalink):

* **a Threads permalink** (``threads.com`` or ``threads.net``,
  ``/@user/post/<code>`` or ``/t/<code>``). The shortcode is NOT the Graph API
  media id (a shortcode decodes to Instagram's internal pk, not the Graph media
  id), so the link is matched by its shortcode against the ``permalink`` the
  archive stored with each row;
* **a bsky.app link by handle**: the record key is matched against the
  AT-URIs the archive holds, the handle disambiguating; the user's own handle
  needs no lookup (the DID is the connection's ``platform_user_id``).

Which archive: ``kind="post"`` — the user's own posts and replies
(``x_imported_posts`` / ``x_imported_replies``), what ``post_id`` and
``post_ids`` name; ``kind="reply"`` — the replies other people left
(``x_received_replies``), what ``reply_id`` names. Always ONE account: the
connection the call resolves, so a link never reaches another account's rows.

``link_platform`` lets a call with no ``connection_id`` resolve the account on
the platform the link names (``accounts._one_account``, narrowed to it);
``named_platform`` answers the same for links and AT-URIs that decode on their
own (an x.com status, TikTok or Pin link, a DID bsky.app link).
"""

from __future__ import annotations

import re
from typing import Optional

from app.mcp.common import PINTEREST_URL_RE, TIKTOK_URL_RE, invalid_argument, parse_tweet_id
from app.mcp.errors import McpFailure

#: A Threads post link: ``threads.com/@user/post/<code>``, ``threads.net``
#: too, and the short ``/t/<code>`` form.
_THREADS_URL_RE = re.compile(
    r"(?:^|[/.])threads\.(?:net|com)/(?:@([A-Za-z0-9._]{1,64})/post|t)/([A-Za-z0-9_-]{4,64})"
)
#: A bsky.app post link by HANDLE (the DID form is ``parse_tweet_id``'s).
_BSKY_HANDLE_URL_RE = re.compile(
    r"bsky\.app/profile/([A-Za-z0-9.-]{1,253})/post/([A-Za-z0-9._~:-]{1,32})"
)
_BSKY_POST = "/app.bsky.feed.post/"
#: An X status link (``x.com`` or ``twitter.com``, any subdomain): it decodes
#: on its own (``parse_tweet_id``), and names the platform all the same.
_X_STATUS_URL_RE = re.compile(r"(?:^|[/.])(?:x|twitter)\.com/(?:[^/?#]+/)*status(?:es)?/\d")

#: The shapes ``check_shape`` takes, as ``common.parse_tweet_id`` names them.
_SHAPES = (
    "a post id (X, Threads or Instagram digits, a Facebook <page>_<post> id, "
    "a Bluesky at:// URI) or a link to the post "
    "(x.com …/status/…, threads.com …/post/…, bsky.app …/post/…, tiktok.com …/video/…, pinterest.com/pin/…)"
)


def _threads_link(raw: str) -> Optional[tuple[Optional[str], str]]:
    found = _THREADS_URL_RE.search(raw)
    return (found.group(1), found.group(2)) if found else None


def _bsky_link(raw: str) -> Optional[tuple[str, str]]:
    found = _BSKY_HANDLE_URL_RE.search(raw)
    if not found or found.group(1).startswith("did:"):
        return None
    return found.group(1).lower(), found.group(2)


def _decoded(raw: str, name: str) -> Optional[str]:
    """``parse_tweet_id``'s answer, or None when only the archive can say."""
    try:
        return parse_tweet_id(raw, name)
    except McpFailure:
        return None


def link_platform(value: Optional[str]) -> Optional[str]:
    """``threads`` / ``bluesky`` when ``value`` is a link only the archive resolves."""
    raw = (value or "").strip()
    if not raw or _decoded(raw, "post_id") is not None:
        return None
    if _threads_link(raw):
        return "threads"
    if _bsky_link(raw):
        return "bluesky"
    return None


def is_platform_ref(value: str) -> bool:
    """A platform's own post id or a link to a post — never a Postory UUID."""
    raw = value.strip()
    return _decoded(raw, "post_id") is not None or link_platform(raw) is not None


def named_platform(value: Optional[str]) -> Optional[str]:
    """The platform a link or an AT-URI names, decodable or not; None for bare digits.

    :func:`link_platform` answers only for links the archive must resolve; a
    call with no ``connection_id`` narrows its account by this one, so an
    x.com status link picks the X account as a threads.com link picks the
    Threads one (QA S6: X, Threads and Bluesky connected asked
    ``account_choice_required`` for an x.com link).
    """
    raw = (value or "").strip()
    linked = link_platform(raw)
    if linked or not raw:
        return linked
    if _X_STATUS_URL_RE.search(raw) and _decoded(raw, "post_id") is not None:
        return "x"
    if TIKTOK_URL_RE.search(raw):
        return "tiktok"
    if PINTEREST_URL_RE.search(raw):
        return "pinterest"
    decoded = _decoded(raw, "post_id")
    if decoded is not None and decoded.startswith("at://"):
        return "bluesky"
    return None


def check_shape(value: str, name: str) -> str:
    """The id ``value`` decodes to, else the link as written when only the
    archive resolves it, else the refusal.

    Pure: for the checks that run before any account is resolved
    (``resolve_for_read``).
    """
    raw = (value or "").strip()
    decoded = _decoded(raw, name)
    if decoded is not None:
        return decoded
    if link_platform(raw):
        return raw
    raise invalid_argument(f"{name} must be {_SHAPES}.")


def _matches_code(permalink: Optional[str], code: str) -> bool:
    found = _threads_link(permalink or "")
    return bool(found) and found[1] == code


def _archive(kind: str):
    from app.models.x_import import XImportedPost, XImportedReply
    from app.models.x_received_reply import XReceivedReply

    return (XReceivedReply,) if kind == "reply" else (XImportedPost, XImportedReply)


def _threads_id(db, connection, code: str, kind: str) -> Optional[str]:
    for model in _archive(kind):
        rows = (
            db.query(model.platform_post_id, model.permalink)
            .filter(
                model.social_connection_id == connection.id,
                model.permalink.contains(f"/{code}", autoescape=True),
            )
            .limit(20)
            .all()
        )
        for pid, permalink in rows:
            if _matches_code(permalink, code):
                return str(pid)
    return None


def _bluesky_id(db, connection, handle: str, rkey: str, kind: str) -> Optional[str]:
    own = (connection.platform_username or "").lower().lstrip("@")
    if kind == "post" and handle == own and connection.platform_user_id:
        return f"at://{connection.platform_user_id}{_BSKY_POST}{rkey}"
    for model in _archive(kind):
        rows = (
            db.query(model.platform_post_id, model.permalink)
            .filter(
                model.social_connection_id == connection.id,
                model.platform_post_id.endswith(f"{_BSKY_POST}{rkey}", autoescape=True),
            )
            .limit(20)
            .all()
        )
        named = [
            str(pid) for pid, permalink in rows
            if f"/profile/{handle}/post/{rkey}" in (permalink or "").lower()
        ]
        if len(named) == 1 or (not named and len(rows) == 1):
            return named[0] if named else str(rows[0][0])
    return None


def _not_found(name: str, kind: str, platform: str) -> McpFailure:
    if kind == "reply":
        return McpFailure(
            f"{name}: Postory's archive of this {platform} account holds no "
            "received reply with that link. Received replies are saved when "
            "the replies under the user's posts are read (list_received_replies).",
            code="not_found", message_id="archive_reply_not_found",
        )
    return McpFailure(
        f"{name}: Postory's archive of this {platform} account holds no post "
        "with that id or link. A post is saved when the account is refreshed "
        "(list_posts refreshes it).",
        code="post_not_found", message_id="archive_post_not_found",
    )


def resolve(db, connection, value: str, name: str, *, kind: str = "post") -> str:
    """The platform id ``value`` names on ``connection``, or the refusal that says why."""
    from app.mcp.accounts import platform_name

    raw = (value or "").strip()
    decoded = _decoded(raw, name)
    if decoded is not None:
        return decoded
    platform = link_platform(raw)
    if platform is None:
        raise invalid_argument(f"{name} must be {_SHAPES}.")
    if platform != connection.platform:
        raise invalid_argument(
            f"{name} is a {platform_name(platform)} link; this account is on "
            f"{platform_name(connection.platform)}."
        )
    if platform == "threads":
        found = _threads_id(db, connection, _threads_link(raw)[1], kind)
    else:
        handle, rkey = _bsky_link(raw)
        found = _bluesky_id(db, connection, handle, rkey, kind)
    if found is None:
        raise _not_found(name, kind, platform_name(platform))
    return found


def require_known_post(db, connection, post_id: Optional[str], name: str = "post_id") -> None:
    """Refuse a Threads or Bluesky ``post_id`` Postory holds nothing under.

    An id, an at:// URI or the user's own bsky.app handle link decodes without
    the archive, so a post that is not there read as ``total: 0`` while a
    stranger's link was ``post_not_found``. Known: one of the
    account's own posts or replies, an anchor a walk created, or the parent or
    conversation of a stored received reply (``received_read.owned_tweet_ids``
    plus ``conversation_id``) — so a stored conversation id keeps selecting.
    X keeps its answer: its fetch of a post's replies is the priced
    ``start_import(post_ids=…)`` the ``post`` block names.
    """
    from app.services.x_data.classify import is_free_platform

    # A network whose replies walk is free (Threads, Bluesky: ``classify``).
    if not post_id or not is_free_platform(connection.platform):
        return
    from app.mcp.accounts import platform_name

    if not holds_post(db, connection, post_id):
        raise _not_found(name, "post", platform_name(connection.platform))


def holds_post(db, connection, post_id: str) -> bool:
    """Whether Postory holds ``post_id`` as this account's post, reply or thread."""
    from app.models.x_received_reply import XReceivedReply
    from app.services.x_data import received_read

    if received_read.owned_tweet_ids(db, connection.id, [post_id]):
        return True
    return (
        db.query(XReceivedReply.id)
        .filter(
            XReceivedReply.social_connection_id == connection.id,
            XReceivedReply.conversation_id == post_id,
        )
        .first()
    ) is not None


def resolve_many(db, connection, values, name: str, *, kind: str = "post") -> tuple[str, ...]:
    """:func:`resolve` for each, deduplicated in order."""
    return tuple(dict.fromkeys(resolve(db, connection, v, name, kind=kind) for v in values or ()))


def _lenient(db, connection, value: str, name: str, kind: str) -> str:
    """A link resolved, a decodable id decoded, anything else as sent.

    For ``get_replies_to_answer``'s ``reply_ids``, which always took the raw
    value: an id the parser does not know (``upe:…``) is answered in
    ``not_found``, as it was. ``post_id`` is strict in both reads: every
    parent and conversation id the received store holds is digits or an
    AT-URI, so a value that is neither
    an id nor a link could only ever match nothing — a silent empty answer.
    """
    raw = (value or "").strip()
    if link_platform(raw):
        return resolve(db, connection, raw, name, kind=kind)
    return _decoded(raw, name) or raw


def resolve_for_read(
    caller, connection_id, *, post_id: Optional[str] = None,
    reply_id: Optional[str] = None, reply_ids=(),
) -> dict:
    """The received-replies reads' selectors as platform ids, and their account.

    Returns ``{connection_id, post_id, reply_id, reply_ids}``. The archive is
    opened only when a selector is a link only it resolves; then the account is
    the one the read resolves (``read_connections``), narrowed to the link's
    platform when the call named none — a Threads link names a Threads post,
    an x.com or twitter.com link an X one (``named_platform``), which then
    opens the account alone — and ``connection_id`` comes back set to it, so the refresh and the read that
    follow act on that same account.
    """
    from app.mcp.accounts import RECEIVED_PLATFORMS, read_connections

    values = [v for v in (post_id, reply_id, *(reply_ids or ())) if v]
    platforms = {link_platform(v) for v in values} - {None}
    # A link that decodes on its own (an x.com / twitter.com status link, a DID
    # bsky.app link) needs no archive, but still names its platform: a call
    # with no account picks it, as a threads.com link picks Threads.
    named = {named_platform(v) for v in values} - {None}
    picks = connection_id is None and len(platforms or named) == 1
    def plain(value: Optional[str], name: str) -> Optional[str]:
        """What needs no archive: a link is kept for the lookup below; any
        other value is an id or the refusal naming ``name``."""
        if not value or link_platform(value):
            return value
        return check_shape(value, name)

    out = {
        "connection_id": connection_id,
        "post_id": plain(post_id, "post_id"),
        "reply_id": plain(reply_id, "reply_id"),
        "reply_ids": list(reply_ids or ()),
    }
    if not platforms and not picks:
        return out
    from app.database import SessionLocal

    narrowed = tuple(platforms or named) if picks else RECEIVED_PLATFORMS
    db = SessionLocal()
    try:
        connection = read_connections(db, caller, connection_id, platforms=narrowed)[0]
        if post_id and link_platform(post_id):
            out["post_id"] = resolve(db, connection, post_id, "post_id", kind="post")
        if reply_id and link_platform(reply_id):
            out["reply_id"] = resolve(db, connection, reply_id, "reply_id", kind="reply")
        out["reply_ids"] = list(dict.fromkeys(
            _lenient(db, connection, r, "reply_ids", "reply") for r in reply_ids or ()
        ))
        out["connection_id"] = connection.id
        return out
    finally:
        db.close()


__all__ = [
    "check_shape", "holds_post", "link_platform", "named_platform", "require_known_post", "resolve", "resolve_for_read",
    "resolve_many",
]
