"""What the FIRST part of a delivery carries — resolved once, for both loops.

``direct.py`` and ``scheduled.py`` each worked this out inline and they had
drifted into two shapes of the same decision: where the topic tag, the
community, the share-with-followers flag and the ghost flag come from when a
delivery is an AI app's (frozen at approval time) versus the user's own (the
post's per-connection settings, falling back to its top-level ones for the
primary account). Both files sat on the 500-line cap, so the shared half lives
here and each loop keeps only its own control flow.

It also carries the delivery's **reply target** — the X post this delivery
answers (``posts.reply_to_platform_post_id``). That is
the one behavioural addition: part 1 of a reply post is sent with
``reply_to=<target>`` instead of ``None``, and parts 2..N keep chaining from the
previous part exactly as before. A RESUMED chain never re-targets — the loops
use the target only when nothing of the chain has gone out yet.

X, Threads and Bluesky, never as a default: LinkedIn takes a
single post and is never passed a target (:func:`reply_target_for` returns
``None`` for it), and the rules that
decide whether a post may carry one at all live in
``services/post_delivery_validation.py`` and ``services/publish/reply_target.py``
— by the time a delivery reaches a worker they have already run.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class DeliveryOptions:
    """The options only part 1 of a chain carries."""

    topic_tag: Optional[str] = None
    community_id: Optional[str] = None
    share_with_followers: bool = True
    is_ghost: bool = False
    #: The post id part 1 replies to (a Threads media id, a Bluesky AT-URI),
    #: or None for an ordinary top-level post.
    reply_to: Optional[str] = None
    #: That post's author, as snapshotted on the draft — the handle X prepends.
    reply_to_author: Optional[str] = None


def reply_author_for(post, platform: str) -> Optional[str]:
    """The author of the post this delivery answers, or ``None`` (not a reply)."""
    if reply_target_for(post, platform) is None:
        return None
    return getattr(post, "reply_to_author_username", None) or None


def x_send_text(part_text: str, index: int, reply_to, opts: DeliveryOptions) -> str:
    """The text actually sent for one X part: part 1 of a reply loses ``@author``.

    X prepends the answered post's handle itself, so a leading ``@author`` in our
    copy went out twice (``services/publish/reply_text.py``). The MCP tools strip
    it at save; this is the belt for every other path — a web edit of a reply's
    text, a draft saved before that rule. Only part 1 AND only while it is sent
    against the delivery's own target: a chained part replies to our previous
    tweet, and a top-level post has no target, so both go out byte-identical.

    Deliberately AFTER approval: ``preflight.fingerprint_for`` hashes the STORED
    text and is not recomputed here, so the approved fingerprint never moves.
    Dropping a mention X shows anyway changes nothing the user approved.
    """
    if index != 0 or not opts.reply_to or reply_to != opts.reply_to:
        return part_text
    from app.services.publish.reply_text import strip_reply_mention

    return strip_reply_mention(part_text, opts.reply_to_author)


def reply_target_for(post, platform: str) -> Optional[str]:
    """The post (X, Threads or Bluesky) this delivery answers, or ``None``.

    ``getattr``: a delivery can run with no ``posts`` row at all (the legacy
    session path passes ``db_post=None``), and an older post
    may have no such attribute on a lightweight stand-in.
    """
    from app.services.networks.registry import supports

    if not supports(platform, "replies") or post is None:
        return None
    return getattr(post, "reply_to_platform_post_id", None) or None


def direct_options(
    db_post,
    publish_task_row,
    *,
    connection_id: str,
    platform: str,
    text: str,
    topic_tag: Optional[str],
    community_id: Optional[str],
    share_with_followers: bool,
    is_ghost: bool,
) -> tuple[DeliveryOptions, str]:
    """``(options, text)`` for one direct publish. Moved from ``direct.py``.

    The arguments are the ones the dispatcher put on the Celery task — the
    composer's values for this one publish, which may differ from what is stored
    on the post. An MCP delivery replaces them with the frozen settings the user
    approved; a web delivery lets the post's per-connection entry win and
    re-reads the copy for that account.
    """
    from app.services.publish.mcp_authorization import is_mcp_delivery

    if is_mcp_delivery(publish_task_row):
        frozen = publish_task_row.confirmed_settings
        community_id = frozen["community_id"]
        share_with_followers = frozen["share_with_followers"]
        # The Threads topic the user approved, frozen by the preflight.
        topic_tag = frozen.get("topic_tag")
        is_ghost = False
    elif db_post:
        settings_map = db_post.per_connection_settings or {}
        entry = settings_map.get(connection_id)
        if entry is not None:
            topic_tag = entry.get("topic_tag", topic_tag)
            community_id = entry.get("community_id", community_id)
            share_with_followers = bool(
                entry.get("share_with_followers", share_with_followers)
            )
            is_ghost = bool(entry.get("is_ghost", is_ghost))
        elif str(db_post.social_connection_id) == connection_id:
            topic_tag = db_post.topic_tag if topic_tag is None else topic_tag
            community_id = db_post.community_id if community_id is None else community_id
            is_ghost = db_post.is_ghost if not is_ghost else is_ghost

        from app.services.post_variants import effective_post_content

        text = effective_post_content(db_post, connection_id)

    return (
        DeliveryOptions(
            topic_tag=topic_tag,
            community_id=community_id,
            share_with_followers=bool(share_with_followers),
            is_ghost=bool(is_ghost),
            reply_to=reply_target_for(db_post, platform),
            reply_to_author=reply_author_for(db_post, platform),
        ),
        text,
    )


def scheduled_options(sp, *, platform: str) -> DeliveryOptions:
    """The same, for one scheduled delivery. Moved from ``scheduled.py``.

    An owner-requested recovery replaces the revoked AI authority but retains
    the approved audience along with the frozen copy, which is what the
    ``parts_confirmed_at`` branch is for.
    """
    from app.services.post_variants import effective_connection_settings

    entry = (
        {"topic_tag": None, "is_ghost": False, **sp.confirmed_settings}
        if sp.parts_confirmed_at is not None and isinstance(sp.confirmed_settings, dict)
        else effective_connection_settings(sp.post, sp.social_connection_id)
    )
    return DeliveryOptions(
        topic_tag=entry["topic_tag"],
        community_id=entry["community_id"],
        share_with_followers=bool(entry["share_with_followers"]),
        is_ghost=bool(entry["is_ghost"]),
        reply_to=reply_target_for(sp.post, platform),
        reply_to_author=reply_author_for(sp.post, platform),
    )


__all__ = [
    "DeliveryOptions",
    "direct_options",
    "reply_author_for",
    "reply_target_for",
    "scheduled_options",
    "x_send_text",
]
