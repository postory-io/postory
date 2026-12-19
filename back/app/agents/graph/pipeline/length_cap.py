"""A length the post's network cannot take, refused before any writer runs.

"Make it 1,000 characters" on an X-only post charged a turn and answered "X allows 280
characters per post, so it stays under 280": the post was already near 280, so nothing the
writer could do met the ask. A requested length over the post's hard platform cap
(``platform_caps``) is refused — an error, never charged — when every post it names is a single
post already within a tenth of that cap; a shorter post is still lengthened up to the cap, with
the existing note. Numbers only: the plan's ``user_char_limit``, the caps, the post's length.
"""

from __future__ import annotations

from typing import Any, Optional

from app.agents.tools.post_core import current_parts, get_post_by_id
from app.agents.tools.post_limits import for_no_account, platform_caps, post_account, turn_destination

#: A post this close to its cap has no room to grow toward a longer ask.
NO_ROOM_SHARE = 0.9
#: The refusal's close; :data:`TEXT_UNCHANGED` when the turn changed the post's media (``edits``).
NOTHING_CHANGED = "Nothing was changed."
TEXT_UNCHANGED = "Its text was not changed."


def main_platform(state: Any, post: Optional[dict]) -> Optional[str]:
    """The platform of the post's main version: its own account's when not the chat's main one, else
    the chat's main account's, else the post's saved one — never this turn's destination. A card on
    no account: its saved one."""
    if for_no_account(post) and (post or {}).get("content_platform"):
        return post["content_platform"]
    return ((post_account(state, post) or {}).get("platform") or state.get("social_connection_platform")
            or (post or {}).get("content_platform"))


def on_main_version(state: Any, post: Optional[dict], networks: list[Optional[str]]) -> bool:
    """Every op (by its ``network``) edits the main version: no destination or the main platform's, and
    no network but the main one (a turn aimed at LinkedIn on a free-X + LinkedIn
    card was measured against X's 280)."""
    main = (main_platform(state, post) or "").casefold()
    destination = (turn_destination(state) or "").casefold()
    return (not destination or destination == main) and all(
        not network or network.casefold() == main for network in networks)


def unreachable_length(state: Any, requested: Optional[int], ops: list[Any]) -> Optional[str]:
    """The reply when ``requested`` characters cannot be reached on any post the edit ``ops`` name
    (each an op with ``post_id`` and ``network``, or a bare post id); None to run. Only when every op
    edits the post's main version (:func:`on_main_version`): another network's version ("make the
    LinkedIn version 1,000 characters" on an X+LinkedIn post) has its own limit, which its writer holds
    (``network_edit.version_limit``)."""
    from app.services.post_length import post_length

    if not requested or not ops:
        return None
    board = [p.get("id") for p in state.get("posts") or []]
    lines = []
    named: dict = {}
    for op in ops:
        named.setdefault(getattr(op, "post_id", op), []).append(getattr(op, "network", None))
    for post_id, networks in named.items():
        post = get_post_by_id(state.get("posts") or [], post_id)
        if post is None or len(current_parts(post)) > 1 or not on_main_version(state, post, networks):
            return None
        platform = main_platform(state, post)
        caps = platform_caps(state, platform, post)
        if not caps or requested <= caps[0][0]:
            return None
        cap, name = caps[0]
        length = post_length(platform, current_parts(post)[0] if current_parts(post) else post.get("post") or "")
        if length < cap * NO_ROOM_SHARE:
            return None
        number = board.index(post_id) + 1 if post_id in board else None
        lines.append(f"{name} allows {cap:,} characters per post, and {f'post {number}' if number else 'this post'} "
                     f"is already {length:,}, so it can't be made {requested:,} characters long there.")
    return " ".join(lines + [NOTHING_CHANGED]) if lines else None
