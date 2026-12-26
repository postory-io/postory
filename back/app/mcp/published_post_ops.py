"""What the app's menu does to a post that went out, for MCP and ``/api/v1``:
edit its text on the network, delete it
from the network, and remove a dead delivery from the calendar. Each runs the
web's own writer, so the refusals are the app's:

* :func:`edit` — ``edit_published_post`` (an MCP tool and
  ``POST /api/v1/posts/{post_id}/edit-on-network``): part 1's text of one live
  delivery, replaced on its network and then in Postory
  (``services/publish/platform_edit.request_platform_edit``). Named by
  ``delivery_id`` (a ``list_published`` item's ``id``), or none when exactly one
  delivery of the post takes an edit. No confirmation: keeps
  one for an immediate publish only;
* :func:`comment` — ``comment_on_published_post`` (an MCP tool and
  ``POST /api/v1/posts/{post_id}/comment-on-network``): a comment under part 1, now or
  later, on every account the post is live on or the named ones
  (``services/publish/live_comment.add_comment``);
* :func:`delete_from_network` — REST only,
  ``POST /api/v1/posts/{post_id}/delete-from-network``
  (``platform_delete.request_platform_delete``);
* :func:`remove` — REST only, ``POST /api/v1/deliveries/{id}/remove``
  (``services/publish/delivery_remove.remove_delivery``, the calendar's remove).

The two deletes are permanent, so no MCP tool and no chat action runs them
Every function runs on a worker thread with its own session; a network call
runs on that thread's own event loop, as ``account_choices_ops`` does.
"""

from __future__ import annotations

import asyncio
from typing import Optional
from uuid import UUID

from app.mcp import identity, links
from app.mcp.errors import McpFailure, refusals_carry
from app.mcp.gates import publisher_for, require_publisher

#: A post id that is not the user's, or names no post at all.
_POST_NOT_FOUND = "No post with this post_id."
#: A remove's miss: a default cancel (``return_to_draft``) that returned the post
#: to draft deleted the delivery itself (``publish/cancel.unschedule_post``).
_REMOVE_NOT_FOUND = (
    "No delivery of this user has this id. A cancel that returned the post to draft "
    "(return_to_draft, the default) has already removed its delivery."
)
#: A ``delivery_id`` that is no delivery of the post on a network.
_DELIVERY_NOT_FOUND = "No published delivery of this post has this delivery_id."


def _session():
    from app.database import SessionLocal

    return SessionLocal()


def _deliveries(db, user, post_id: UUID):
    from app.services.publish.platform_delete import PostNotFound, _require_post, load_deliveries

    deliveries = load_deliveries(db, user.id, post_id)
    try:
        _require_post(db, user.id, post_id, deliveries)
    except PostNotFound:
        raise McpFailure(_POST_NOT_FOUND, code="not_found") from None
    return deliveries


def _face(d) -> dict:
    """Which account a delivery is on: its id, network and handle (structured, never in a sentence)."""
    conn = d.connection
    return {
        "delivery_id": str(d.id),
        "connection_id": str(conn.id) if conn is not None else None,
        "network": d.platform,
        "handle": (conn.platform_username or conn.platform_display_name) if conn is not None else None,
    }


def _why_not(d, row: dict) -> Optional[str]:
    """Why ``d`` takes no edit now (our own words), or None when it does."""
    from app.services.networks.capability_copy import capability_reason
    from app.services.networks.registry import PROVIDERS
    from app.services.publish.platform_delete import IN_FLIGHT, PARTLY_DELETED, PUBLISHED

    if d.connection is None:
        return "The account it went out on is no longer connected."
    if d.status == IN_FLIGHT:
        return "It is still being published."
    if d.status not in (PUBLISHED, PARTLY_DELETED) or d.ids[0] in d.done:
        return "It was deleted from its network."
    state = row.get("edit_capability")
    if state != "available":
        provider = PROVIDERS.get(d.platform)
        name = provider.network_name if provider is not None else d.platform
        return capability_reason("edit_published", state, name) or f"{name} does not take an edit."
    return None


def edit(caller, post_id: UUID, delivery_id: Optional[UUID], text: str) -> dict:
    """Worker thread: ``edit_published_post``'s body (module docstring)."""
    db = _session()
    try:
        # The user's own chat (``caller.in_app``) takes the in-app gate, as a Studio publish does.
        user = publisher_for(db, caller)
        deliveries = _deliveries(db, user, post_id)
        post_url = links.draft_url(post_id)
        # The post is the user's from here: every refusal carries its link.
        with refusals_carry(post_url=post_url):
            return _edit(db, user, post_id, delivery_id, text, deliveries, post_url)
    finally:
        db.close()


def _edit(db, user, post_id: UUID, delivery_id: Optional[UUID], text: str, deliveries, post_url: str) -> dict:
    """:func:`edit` once the post is known to be the user's."""
    from app.services.publish.platform_edit import describe_with_edit, request_platform_edit

    if delivery_id is not None:
        chosen = next((d for d in deliveries if d.id == delivery_id), None)
        if chosen is None:
            raise McpFailure(_DELIVERY_NOT_FOUND, code="not_found")
    else:
        reasons = [(d, _why_not(d, describe_with_edit(db, d, user))) for d in deliveries]
        editable = [d for d, why in reasons if why is None]
        if len(editable) > 1:
            raise McpFailure(
                "This post is live on several accounts that take an edit. Ask the user which one, then name "
                "it by delivery_id.",
                code="delivery_choice_required",
                deliveries=[_face(d) for d in editable],
            )
        if not editable:
            raise McpFailure(
                "No delivery of this post can be edited on its network now; each delivery says why."
                if deliveries else "This post never went out, so there is no live post to edit.",
                code="not_editable",
                deliveries=[{**_face(d), "reason": why} for d, why in reasons],
            )
        chosen = editable[0]
    identity.noted(chosen.connection)
    db.commit()  # the reads above end here; the service holds no transaction across the network call
    asyncio.run(request_platform_edit(db, user, post_id, chosen.id, text))
    return {
        "status": "edited",
        "post_id": str(post_id),
        **_face(chosen),
        "permalink": getattr(chosen.row, "platform_post_url", None),
        "post_url": post_url,
        "message": "Part 1's text was changed on the network and in Postory.",
    }


def comment(caller, post_id: UUID, text: str, delay_seconds: Optional[int], delivery_ids: list[UUID],
            connection_ids: list[UUID]) -> dict:
    """Worker thread: ``comment_on_published_post``'s body (module docstring)."""
    from app.services.publish import live_comment
    from app.services.publish.platform_delete import PostNotFound

    db = _session()
    try:
        user = publisher_for(db, caller)
        in_app = getattr(caller, "in_app", False)
        post_url = links.draft_url(post_id)
        try:
            with refusals_carry(post_url=post_url):
                done = live_comment.add_comment(
                    db, user, post_id, text, delay_seconds=delay_seconds or 0, delivery_ids=delivery_ids,
                    connection_ids=connection_ids, via="chat" if in_app else caller.created_via,
                    # An outside app's access is checked again before the comment goes; the user's own chat is the user.
                    grant=None if in_app or caller.grant_id is None else (caller.grant_id, user.token_version or 0),
                )
        except PostNotFound:
            raise McpFailure(_POST_NOT_FOUND, code="not_found") from None
        return {
            "status": "queued",
            "post_id": str(post_id),
            **done,
            "post_url": post_url,
            "message": "The comment is queued under each account in `added` and goes out at its `goes_out_at`.",
        }
    finally:
        db.close()


def stop(caller, post_id: UUID, connection_ids: Optional[list[UUID]] = None) -> dict:
    """Worker thread: what of the post still waits never goes out — a comment added to it, a thread's next
    part, an upload its network holds nothing of (the Postory Agent's ``published`` stop; an AI app names
    the delivery to ``cancel_scheduled``)."""
    from app.models.post import Post
    from app.services.publish import stop_waiting

    db = _session()
    try:
        user = publisher_for(db, caller)
        if db.query(Post.id).filter(Post.id == post_id, Post.user_id == user.id).first() is None:
            _deliveries(db, user, post_id)  # deleted in Postory, still live on a network: theirs all the same
        return {"post_id": str(post_id), "post_url": links.draft_url(post_id),
                **stop_waiting.stop(db, user, [post_id], connection_ids=connection_ids or None)}
    finally:
        db.close()


def delete_from_network(caller, post_id: UUID, delivery_ids: list[UUID], connection_ids: list[UUID]) -> dict:
    """Worker thread: the REST-only ``delete_published_post`` (module docstring).

    A named id that is no delivery (or account) of the post is ``not_found``
    before anything is deleted; the web's dialog sends only its own rows."""
    from app.services.publish.platform_delete import DELETED, request_platform_delete

    db = _session()
    try:
        user = require_publisher(db, caller)
        deliveries = _deliveries(db, user, post_id)
        unknown = [str(i) for i in delivery_ids if all(d.id != i for d in deliveries)]
        unknown += [str(i) for i in connection_ids if all(d.connection_id != i for d in deliveries)]
        if unknown:
            raise McpFailure(
                "These ids are no published delivery (or account) of this post.", code="not_found", ids=unknown,
            )
        db.commit()
        items = asyncio.run(request_platform_delete(db, user, post_id, connection_ids, delivery_ids))
        named = {str(i) for i in delivery_ids}
        accounts = {str(i) for i in connection_ids}
        left = [
            item["delivery_id"] for item in items
            if (item["delivery_id"] in named if named else item["connection_id"] in accounts)
            and item["status"] != DELETED
        ]
        return {"post_id": str(post_id), "deliveries": items, "not_deleted": left}
    finally:
        db.close()


def remove(caller, scheduled_post_id: UUID) -> dict:
    """Worker thread: the REST-only ``remove_delivery`` (module docstring)."""
    from fastapi import HTTPException

    from app.services.publish.delivery_remove import remove_delivery

    db = _session()
    try:
        user = require_publisher(db, caller)
        try:
            out = remove_delivery(db, user, scheduled_post_id)
        except HTTPException as exc:
            db.rollback()
            if exc.status_code == 404:
                raise McpFailure(_REMOVE_NOT_FOUND, code="not_found") from None
            raise
        return {
            "removed": True,
            "scheduled_post_id": str(scheduled_post_id),
            "post_id": str(out["post_id"]),
            "post_status": out["post_status"],
        }
    finally:
        db.close()


__all__ = ["comment", "delete_from_network", "edit", "remove", "stop"]
