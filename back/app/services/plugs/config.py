"""A post's Auto-plug as the composer sets it, and its save-time checks.

The conditional sibling of the first comment (``services/posts/comment.py``):
``plug_min_likes`` likes within ``plug_window_minutes`` of a delivery going out
→ ``plug_reply`` under part 1 and/or a repost (``plug_repost``). Active iff the
threshold is set and at least one action is (``plug_active``).

* Each action goes only where the account's network takes it (the registry's
  ``auto_plug_reply`` / ``auto_plug_repost``; LinkedIn takes neither). On a
  post for X and LinkedIn the plug is fine — X watches, LinkedIn does not; it
  is refused (422 ``capability_unsupported``) when no account of the post
  takes an action it sets.
* The reply is held to each account's own text limit (``comment.over_limit``),
  a refusal is 422 ``auto_plug_reply_too_long`` naming the account.
* A plug with neither action is 422 ``auto_plug_no_action``.
* Never on a ghost post or a post that is itself a reply (``excluded``), as the
  first comment: those deliveries start no run.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

REPLY = "auto_plug_reply"
REPOST = "auto_plug_repost"
#: The composer's window choices, in minutes (1 h, 6 h, 12 h, 24 h, 3 days, 7 days).
WINDOW_MINUTES: tuple[int, ...] = (60, 360, 720, 1440, 4320, 10080)
DEFAULT_WINDOW_MINUTES = 1440
MIN_LIKES, MAX_LIKES = 1, 100_000
#: The 422 codes of a plug save.
NO_ACTION = "auto_plug_no_action"
REPLY_TOO_LONG = "auto_plug_reply_too_long"


def reply_text(post: Any) -> str:
    return (getattr(post, "plug_reply", None) or "").strip()


def plug_active(post: Any) -> bool:
    """A threshold and at least one action."""
    if post is None or getattr(post, "plug_min_likes", None) is None:
        return False
    return bool(reply_text(post)) or bool(getattr(post, "plug_repost", False))


def window_minutes(post: Any) -> int:
    return int(getattr(post, "plug_window_minutes", None) or DEFAULT_WINDOW_MINUTES)


def actions_for(post: Any, platform: str | None) -> tuple[bool, bool]:
    """``(reply, repost)``: what an active plug of ``post`` does on ``platform``'s network."""
    from app.services.networks.registry import supports

    if not plug_active(post):
        return False, False
    return (
        bool(reply_text(post)) and supports(platform, REPLY),
        bool(getattr(post, "plug_repost", False)) and supports(platform, REPOST),
    )


def excluded(post: Any, connection: Any) -> bool:
    """A ghost delivery or a reply post: no plug, as no first comment (``post_plan``)."""
    if getattr(post, "reply_to_platform_post_id", None):
        return True
    from app.services.post_variants import effective_connection_settings

    return bool(effective_connection_settings(post, connection.id)["is_ghost"])


def _values(post: Any) -> tuple:
    return (post.plug_min_likes, post.plug_window_minutes, post.plug_reply, bool(post.plug_repost))


def apply_plug_fields(post: Any, data: Any, *, user: Any, grant_id: Any = None) -> None:
    """Write the supplied plug fields onto ``post`` (a create, a composer save,
    MCP's ``set_auto_plug``).

    A null threshold removes the plug whole; a threshold without a window
    takes the default (24 h). A write that changes the plug makes it
    ``grant_id``'s (an AI app or API key; None: the user's own, who so takes
    over an app's plug); one that resends the same values leaves its owner.
    A new or changed plug needs it in ``user``'s plan (``PlanLimit``).
    """
    provided = data.model_fields_set
    if not provided & {"plug_min_likes", "plug_window_minutes", "plug_reply", "plug_repost"}:
        return
    before = _values(post)
    if "plug_min_likes" in provided:
        post.plug_min_likes = data.plug_min_likes
    if "plug_window_minutes" in provided:
        post.plug_window_minutes = data.plug_window_minutes
    if "plug_reply" in provided:
        post.plug_reply = (data.plug_reply or "").strip() or None
    if "plug_repost" in provided:
        post.plug_repost = bool(data.plug_repost)
    if post.plug_min_likes is None:
        post.plug_window_minutes, post.plug_reply, post.plug_repost = None, None, False
    elif post.plug_window_minutes is None:
        post.plug_window_minutes = DEFAULT_WINDOW_MINUTES
    if post.plug_min_likes is None:
        post.plug_mcp_grant_id = None
    elif _values(post) != before:
        from app.plans import FEATURE_AUTO_PLUGS
        from app.services.plan_limits import plan_features

        plan_features.require(user, FEATURE_AUTO_PLUGS)
        post.plug_mcp_grant_id = grant_id


def check_plug(db: Session, post: Any, user_id: UUID) -> None:
    """422 when the plug the post is about to be saved with cannot work: no
    action, an action none of its accounts' networks takes, or a reply past
    an account's limit."""
    if getattr(post, "plug_min_likes", None) is None:
        return
    from app.services.coded_http_error import CodedHTTPException

    if not plug_active(post):
        raise CodedHTTPException(422, "An Auto-plug needs a reply, a repost or both.", code=NO_ACTION)
    from app.services.networks.capability_gate import capability_refusal
    from app.services.networks.registry import PROVIDERS, supports
    from app.services.posts.comment import _post_connections, over_limit

    judged = [c for c in _post_connections(db, post) if (c.platform or "") in PROVIDERS]
    if not judged:
        return
    wanted = [(REPLY, bool(reply_text(post))), (REPOST, bool(post.plug_repost))]
    for name, on in wanted:
        if on and not any(supports(c.platform, name) for c in judged):
            primary = getattr(post, "social_connection_id", None)
            first = next((c for c in judged if str(c.id) == str(primary)), judged[0])
            raise capability_refusal(first, name)
    text = reply_text(post)
    if not text:
        return
    for connection in judged:
        if not supports(connection.platform, REPLY):
            continue
        over = over_limit(connection, text)
        if over is not None:
            limit, count = over
            raise CodedHTTPException(
                422,
                "The Auto-plug reply is longer than this account's network allows.",
                code=REPLY_TOO_LONG,
                fields={
                    "connection_id": str(connection.id), "platform": connection.platform,
                    "handle": connection.platform_username, "limit": limit, "count": count,
                },
            )
