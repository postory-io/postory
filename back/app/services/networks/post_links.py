"""The post links only Postory's archive of an account can turn into an id.

Each network here has links that carry no platform id (``mcp/post_refs`` says
which ids and links decode on their own), so the link is matched against what
the archive stored:

* **a Threads permalink** (``threads.com`` or ``threads.net``,
  ``/@user/post/<code>`` or ``/t/<code>``). The shortcode is NOT the Graph API
  media id (a shortcode decodes to Instagram's internal pk, not the Graph media
  id), so it is matched against the ``permalink`` of each row;
* **a bsky.app link by handle**: the record key is matched against the AT-URIs
  the archive holds, the handle disambiguating; the user's own handle needs no
  lookup (the DID is the connection's ``platform_user_id``);
* **an Instagram post or reel link**: the shortcode, as a Threads one. A comment
  is stored with its POST's link, so a reply is named only by a link that
  carries the comment (``/p/<code>/c/<id>``), never by the post's;
* **a Facebook post, reel or video link**: its number (or ``pfbid``) is matched
  against the permalinks and the ``<page>_<post>`` ids; a reply needs the link's
  ``comment_id``. A share link (``/share/…``, ``fb.watch``) names no post.

``kind="post"`` looks through the user's own posts and replies, ``kind="reply"``
through the replies other people left. Always ONE connection's rows.
"""

from __future__ import annotations

import re
from typing import Optional

from sqlalchemy import or_

_THREADS_URL_RE = re.compile(
    r"(?:^|[/.])threads\.(?:net|com)/(?:@([A-Za-z0-9._]{1,64})/post|t)/([A-Za-z0-9_-]{4,64})"
)
#: A bsky.app post link by HANDLE (the DID form decodes on its own).
_BSKY_HANDLE_URL_RE = re.compile(
    r"bsky\.app/profile/([A-Za-z0-9.-]{1,253})/post/([A-Za-z0-9._~:-]{1,32})"
)
_BSKY_POST = "/app.bsky.feed.post/"
#: The author's name first or not; ``/c/<id>`` after the code is one comment.
_INSTAGRAM_URL_RE = re.compile(
    r"(?:^|[/.])(?:instagram\.com|instagr\.am)/(?:(?!share/)[A-Za-z0-9._]{1,30}/)?"
    r"(?:p|reels?|tv)/([A-Za-z0-9_-]{5,64})(?:/c/(\d{1,25}))?"
)
_FACEBOOK_URL_RE = re.compile(r"(?:^|[/.])(?:facebook|fb)\.com/")
_FACEBOOK_KEY_RE = re.compile(
    r"(?:/(?:posts|reels?|videos)/(?:[^/?#]+/)?|[?&](?:story_fbid|v)=)(pfbid[A-Za-z0-9]+|\d{3,25})(?![A-Za-z0-9_-])"
)


def _threads_link(raw: str) -> Optional[tuple[Optional[str], str]]:
    found = _THREADS_URL_RE.search(raw)
    return (found.group(1), found.group(2)) if found else None


def _bsky_link(raw: str) -> Optional[tuple[str, str]]:
    found = _BSKY_HANDLE_URL_RE.search(raw)
    if not found or found.group(1).startswith("did:"):
        return None
    return found.group(1).lower(), found.group(2)


def _instagram_link(raw: str) -> Optional[tuple[str, Optional[str]]]:
    """``(shortcode, comment id)``."""
    found = _INSTAGRAM_URL_RE.search(raw)
    return (found.group(1), found.group(2)) if found else None


def _facebook_link(raw: str) -> Optional[tuple[str, Optional[str]]]:
    """``(post key, comment id)``; a reply to a comment names its own id."""
    found = _FACEBOOK_URL_RE.search(raw) and _FACEBOOK_KEY_RE.search(raw)
    if not found:
        return None
    comment = re.search(r"[?&]reply_comment_id=(\d+)", raw) or re.search(r"[?&]comment_id=(\d+)", raw)
    return found.group(1), comment.group(1) if comment else None


def _models(kind: str):
    from app.models.x_import import XImportedPost, XImportedReply
    from app.models.x_received_reply import XReceivedReply

    return (XReceivedReply,) if kind == "reply" else (XImportedPost, XImportedReply)


def _saved(db, connection, models, where, accepts) -> Optional[str]:
    """The id of this account's first saved row under ``where`` that ``accepts``."""
    for model in models:
        rows = (
            db.query(model.platform_post_id, model.permalink)
            .filter(model.social_connection_id == connection.id, where(model))
            .limit(20)
            .all()
        )
        for pid, permalink in rows:
            if accepts(str(pid), permalink or ""):
                return str(pid)
    return None


def _threads_id(db, connection, raw: str, kind: str) -> Optional[str]:
    code = _threads_link(raw)[1]
    return _saved(
        db, connection, _models(kind),
        lambda m: m.permalink.contains(f"/{code}", autoescape=True),
        lambda _, permalink: (_threads_link(permalink) or (None, None))[1] == code,
    )


def _bluesky_id(db, connection, raw: str, kind: str) -> Optional[str]:
    handle, rkey = _bsky_link(raw)
    own = (connection.platform_username or "").lower().lstrip("@")
    if kind == "post" and handle == own and connection.platform_user_id:
        return f"at://{connection.platform_user_id}{_BSKY_POST}{rkey}"
    for model in _models(kind):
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


def _is_id(pid: str, key: str) -> bool:
    """``pid`` is ``key``, bare or as Facebook's ``<parent>_<key>``."""
    return pid == key or pid.endswith(f"_{key}")


def _has_id(model, key: str):
    return or_(model.platform_post_id == key, model.platform_post_id.endswith(f"_{key}", autoescape=True))


def _comment_id(db, connection, comment: Optional[str]) -> Optional[str]:
    """The received comment ``comment``: comments share their post's link, so
    nothing but the comment's own id names one."""
    if not comment:
        return None
    return _saved(
        db, connection, _models("reply"),
        lambda m: _has_id(m, comment), lambda pid, _: _is_id(pid, comment),
    )


def _instagram_id(db, connection, raw: str, kind: str) -> Optional[str]:
    code, comment = _instagram_link(raw)
    if kind == "reply":
        return _comment_id(db, connection, comment)
    # The account's own posts only: an own comment carries its post's link too.
    return _saved(
        db, connection, _models(kind)[:1],
        lambda m: m.permalink.contains(f"/{code}", autoescape=True),
        lambda _, permalink: (_instagram_link(permalink) or ("", None))[0] == code,
    )


def _facebook_id(db, connection, raw: str, kind: str) -> Optional[str]:
    key, comment = _facebook_link(raw)
    if kind == "reply":
        return _comment_id(db, connection, comment)
    return _saved(
        db, connection, _models(kind)[:1],
        lambda m: or_(m.permalink.contains(key, autoescape=True), _has_id(m, key)),
        lambda pid, permalink: _is_id(pid, key) or (_facebook_link(permalink) or ("", None))[0] == key,
    )


#: Each network's link reader and its match in the archive.
_LINKS = {
    "threads": (_threads_link, _threads_id),
    "bluesky": (_bsky_link, _bluesky_id),
    "instagram": (_instagram_link, _instagram_id),
    "facebook": (_facebook_link, _facebook_id),
}


def platform_of(raw: str) -> Optional[str]:
    """The network whose link ``raw`` is, or None."""
    return next((platform for platform, (read, _) in _LINKS.items() if read(raw)), None)


def saved_id(db, connection, raw: str, kind: str) -> Optional[str]:
    """The id the link ``raw`` (of ``connection``'s network) has in its archive."""
    return _LINKS[platform_of(raw)][1](db, connection, raw, kind)


def is_opaque(raw: str) -> bool:
    """A link that names its post by a token no refresh can turn into an id."""
    link = _facebook_link(raw)
    return bool(link) and link[0].startswith("pfbid")


__all__ = ["is_opaque", "platform_of", "saved_id"]
