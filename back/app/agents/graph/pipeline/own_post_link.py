"""A message that is only a link to one of the user's own posts.

A bare bsky.app link to the user's own post, pasted in the Home chat, was routed
to CREATE and came back as three new Threads drafts. With nothing else said, a
link to the user's OWN post means "look at this post" — its comments, its
numbers — never "write posts from it".

Decided by structured facts only, as ``looks_like_bare_handle`` is:
the message's SHAPE is one URL and nothing else, the URL's path names a post
(``bsky.app/profile/<handle>/post/<rkey>``, ``x.com/<handle>/status/<id>``,
``threads.com/@<handle>/post/<code>``), and its handle is one of the user's
connected accounts on that network (``connected_accounts``). ``route_mapper``
then makes the turn CONSULT on a consultant surface, the link is not read as a
web page, and the consultant gets the fact (:func:`facts`).

A link to the user's own post sent WITH words ("…")
is found too (``bare`` False): the router's intent
stands, and when it is CONSULT the link is not read as a web page either — the
page read added ``web_page`` and its credits to a turn that reads the post
through the channel's data. Someone else's link keeps the page read; a CREATE
turn keeps it too (the writer writes from the post's text).
"""

from __future__ import annotations

from typing import Any, Optional
from urllib.parse import urlsplit

#: This turn's own-post link (``{"url", "bare", "id", "platform", "username"}``) or
#: None; set by ``route_mapper`` every turn.
OWN_POST_LINK_KEY = "_own_post_link"

_X_HOSTS = ("x.com", "twitter.com", "mobile.twitter.com", "mobile.x.com")
_THREADS_HOSTS = ("threads.com", "threads.net")


def _post_handle(url: str) -> Optional[tuple[str, str]]:
    """``(platform, handle)`` when ``url`` is a post link, else None."""
    try:
        parts = urlsplit(url if "://" in url else f"https://{url}")
    except ValueError:
        return None
    host = (parts.hostname or "").lower().removeprefix("www.")
    path = [p for p in parts.path.split("/") if p]
    if host == "bsky.app" and len(path) >= 4 and path[0] == "profile" and path[2] == "post":
        return "bluesky", path[1]
    if host in _X_HOSTS and len(path) >= 3 and path[1] == "status" and path[2].isdigit():
        return "x", path[0]
    if host in _THREADS_HOSTS and len(path) >= 3 and path[0].startswith("@") and path[1] == "post":
        return "threads", path[0][1:]
    return None


def own_post_link(state: Any, message: str) -> Optional[dict]:
    """The user's account the post link in ``message`` belongs to, or None.

    ``bare``: the link is the whole message. The link is the message's first URL
    (``find_url``, the one the turn's link read takes: one typed without a scheme
    gets https://, so ``turn_own_post_link`` matches it)."""
    from app.agents.graph.pipeline.source_request import turn_url

    raw = (message or "").strip()
    if not raw:
        return None
    bare = not any(c.isspace() for c in raw)
    raw = turn_url(state, raw)
    found = _post_handle(raw) if raw else None
    if found is None:
        return None
    platform, handle = found
    from app.agents.shared.connected_accounts import connected_accounts

    wanted = handle.lower().lstrip("@")
    for account in connected_accounts(state):
        if account.get("platform") == platform and (account.get("username") or "").lower().lstrip("@") == wanted:
            return {"url": raw, "bare": bare, **account}
    return None


def turn_own_post_link(state: Any, url: str) -> Optional[dict]:
    """This turn's own-post link when it is ``url``."""
    link = state.get(OWN_POST_LINK_KEY)
    return link if isinstance(link, dict) and link.get("url") == url else None


def facts(link: dict) -> str:
    """The consultant's block for an own-post link. Ends with a blank line."""
    head = (
        "## The link in this message\n"
        f"- Link: {link['url']}\n"
        f"- It is the user's OWN post on {link['platform']} (@{link.get('username')}, channel id "
        f"{link['id']})"
    )
    read = (f"`get_replies_to_answer` with channel=\"{link['id']}\" and post set to the link: "
            "its comments still to answer, read live")
    if not link.get("bare", True):
        return (
            f"{head}. It was not read as a web page: do what the message asks about it through "
            f"the channel's data. For its comments, call {read}.\n\n"
        )
    return (
        f"{head}, sent with no other words: they want to look at that post, not posts "
        "written from it.\n"
        f"- Call {read}. Draft the answers and offer them with "
        "`propose_replies` as usual; no comment: say so. Never hand off to the writer for it.\n\n"
    )


__all__ = ["OWN_POST_LINK_KEY", "facts", "own_post_link", "turn_own_post_link"]
