"""Which KIND of id an agent passed, when it is the wrong one (MCP Wave A F3).

Four ids travel on this surface and an agent mixes them up: a draft's
``post_id``, a ``scheduled_post_id`` (one queued delivery), a publish
``task_id`` (from ``publish_draft``) and an X post id (digits). A bare
``not_found`` on ``get_draft`` / ``get_publish_status`` / ``cancel_scheduled``
sent the agent hunting for a typo when the id was real — just the other kind.

* **Digits** never reach a lookup: :func:`parse_id` refuses them as
  ``invalid_argument`` as ``parse_uuid`` always did, now with a hint naming
  the id an X post id and the tool that gives the right one.
* **A UUID of another kind** is looked up, cheaply (primary-key hits), ONLY
  among the caller's own rows and only where the publishing surface would show
  them — a Post that is not a session shadow and is on no account or an X,
  Threads, Bluesky or LinkedIn account, a ScheduledPost or PublishTask on one. A foreign
  id, or one on another platform, gets no hint: the answer must not become an
  existence oracle (``common.require_post_in_scope``).

Our own sentences only; nothing a user supplied is echoed (``errors``).
"""

from __future__ import annotations

from typing import Annotated, Any, Optional
from uuid import UUID

from pydantic import Field

from app.mcp.common import publish_platforms, invalid_argument, parse_uuid
from app.mcp.errors import McpFailure

#: Where each asked-for id comes from — the tail of the digits hint.
_SOURCE = {
    "post_id": "list_drafts or create_draft",
    "task_id": "publish_draft (task_id) or list_scheduled (scheduled_post_id)",
    "scheduled_post_id": "list_scheduled or get_draft's schedules",
}

_IS_POST = "That id is a draft's post_id, not a {want}. "
_IS_SCHEDULED = "That id is a scheduled_post_id (one queued delivery), not a {want}. "
_IS_TASK = "That id is a publish task_id (a publish-now delivery), not a {want}. "

#: ``asked`` → ``{found kind: hint}``. Only the pairs that can be confused.
_HINTS = {
    "post_id": {
        "scheduled": _IS_SCHEDULED + "Read it with get_publish_status; its post_id is the draft.",
        "task": _IS_TASK + "Read it with get_publish_status; its post_id is the draft.",
    },
    "task_id": {
        "post": _IS_POST + "get_draft lists its schedules; each schedule id works "
        "here, as does publish_draft's task_id.",
    },
    "scheduled_post_id": {
        "task": _IS_TASK + "Nothing of it still waits, so it cannot be cancelled; get_publish_status reads it.",
        "post": _IS_POST + "Take the scheduled_post_id from get_draft's schedules "
        "or from list_scheduled.",
    },
}
_WANT = {"post_id": "draft's post_id", "task_id": "delivery id",
         "scheduled_post_id": "scheduled_post_id"}


def parse_id(value: Optional[str], name: str) -> Optional[UUID]:
    """``parse_uuid``, plus a hint when the value is an X post id (digits)."""
    if value is not None and isinstance(value, str) and value.strip().isdigit():
        failure = invalid_argument(f"{name} is not a valid id: send it exactly as Postory returned it.")
        failure.fields["hint"] = (
            f"That is an X post id, not a Postory id. {name} comes from "
            f"{_SOURCE[name]}."
        )
        failure.fields["hint_id"] = f"x_post_id.{name}"
        raise failure
    return parse_uuid(value, name)


#: A ``post_id`` that also takes a link to the post.
PostRef = Annotated[str, Field(max_length=300)]


def post_ref(value: str) -> Any:
    """``value`` as a post's id, or the ``PostLink`` of a pasted link to one (:func:`post_id_of` reads it)."""
    from app.services.posts import post_link

    link = post_link.parse(value)
    if link is None:
        return parse_id(value, "post_id")
    return link.post_id or link


def post_id_of(db, user_id, ref: Any) -> UUID:
    """The id :func:`post_ref` named. A preview link of a post that is not the caller's, or is gone, is one
    ``not_found``: the answer never says which."""
    if isinstance(ref, UUID):
        return ref
    from app.services.posts import post_link

    post = post_link.resolve(db, user_id, ref)
    if post is None:
        raise McpFailure("Draft not found.", code="not_found")
    return post.id


def _found_kind(db, user_id, value: UUID, kinds) -> Optional[str]:
    """The first of ``kinds`` the CALLER owns under this id, in the publishing scope."""
    from app.mcp.drafts_ops import HIDDEN_STATUS
    from app.models.post import Post
    from app.models.publish_task import PublishTask
    from app.models.scheduled_post import ScheduledPost
    from app.models.social_connection import SocialConnection

    for kind in kinds:
        if kind == "post":
            hit = (
                db.query(Post.id)
                .outerjoin(SocialConnection, Post.social_connection_id == SocialConnection.id)
                .filter(
                    Post.id == value,
                    Post.user_id == user_id,
                    Post.status != HIDDEN_STATUS,
                    (Post.social_connection_id.is_(None)) | (SocialConnection.platform.in_(publish_platforms())),
                )
                .first()
            )
        elif kind == "scheduled":
            hit = (
                db.query(ScheduledPost.id)
                .join(SocialConnection, ScheduledPost.social_connection_id == SocialConnection.id)
                .filter(
                    ScheduledPost.id == value,
                    ScheduledPost.user_id == user_id,
                    SocialConnection.platform.in_(publish_platforms()),
                )
                .first()
            )
        else:
            hit = (
                db.query(PublishTask.id)
                .filter(
                    PublishTask.id == value,
                    PublishTask.user_id == user_id,
                    PublishTask.platform.in_(publish_platforms()),
                )
                .first()
            )
        if hit is not None:
            return kind
    return None


def wrong_kind_fields(db, user_id, value: UUID, asked: str) -> dict:
    """``hint`` and ``hint_id`` (``wrong_id.<asked>.<kind>``, which the REST
    adapter maps to its routes) for a ``not_found`` on ``asked``, or ``{}``
    when the id is no other kind the caller owns. ``asked`` is the parameter
    name."""
    hints = _HINTS[asked]
    kind = _found_kind(db, user_id, value, tuple(hints))
    if not kind:
        return {}
    return {"hint": hints[kind].format(want=_WANT[asked]), "hint_id": f"wrong_id.{asked}.{kind}"}


def raise_post_not_found(db, user_id, post_id: UUID, exc: Exception) -> None:
    """Re-raise ``posts_service.get_post``'s 404 — with the kind hint when the
    id is a delivery the caller owns, else unchanged."""
    if getattr(exc, "status_code", None) != 404:
        raise exc
    fields = wrong_kind_fields(db, user_id, post_id, "post_id")
    if not fields:
        raise exc
    raise McpFailure("Draft not found.", code="not_found", **fields) from exc


__all__ = ["PostRef", "parse_id", "post_id_of", "post_ref", "raise_post_not_found", "wrong_kind_fields"]
