"""Edit a published post's text on its network (capability ``edit_published``;
Facebook is the first network that takes it).

The web's dialog (part 1 of one delivery, which the user confirms), MCP's
``edit_published_post`` and ``POST /api/v1/posts/{post_id}/edit-on-network``
(``mcp/published_post_ops``) run this one writer. No
confirmation over MCP: only an immediate publish asks.
Deleting stays the user's own act (``platform_delete``). The network takes the new text first;
only then Postory's copy follows — the delivery's snapshot (the record of what
is live) and the post's text for that account: the post's own text when the
account is its only one, else that account's own version, so another account's
copy (whose live post did not change) stays as it is.
"""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.services.networks.base import PartRequest
from app.services.networks.capability_gate import require_capability
from app.services.networks.registry import PROVIDERS
from app.services.publish.platform_delete import (
    PARTLY_DELETED,
    PUBLISHED,
    Delivery,
    PostNotFound,
    _require_post,
    describe,
    load_deliveries,
)

logger = logging.getLogger(__name__)


class DeliveryNotFound(LookupError):
    """The post has no published delivery with this id."""


def edit_capability(d: Delivery) -> str:
    provider = PROVIDERS.get(d.platform)
    if provider is None or d.connection is None:
        return "unsupported"
    return provider.capability_state(d.connection, "edit_published")


def live_text(db: Session, d: Delivery) -> Optional[str]:
    """Part 1 as it went out: the delivery's snapshot, else the post's copy for the account."""
    snapshot = d.row.resolved_parts or []
    if snapshot and isinstance(snapshot[0], dict) and isinstance(snapshot[0].get("text"), str):
        return snapshot[0]["text"]
    post = db.get(Post, d.row.post_id)
    if post is None or d.connection is None:
        return None
    from app.services.post_variants import effective_post_content

    return effective_post_content(post, d.connection)


def _live_settings(db: Session, d: Delivery, text: str):
    """Part 1's network settings as it went out: the delivery's snapshot (none
    kept there: the defaults), else what the post stores for the account."""
    snapshot = d.row.resolved_parts or []
    frozen = None
    if snapshot and isinstance(snapshot[0], dict):
        frozen = snapshot[0].get("network_settings") or {}
    return PROVIDERS[d.platform].delivery_settings(db, PartRequest(
        user_id=d.row.user_id, connection_id=d.connection.id, text=text, post_id=d.row.post_id,
        media_ids=None, reply_to=None, is_first=True, settings={"network_settings": frozen},
    ))


def describe_with_edit(db: Session, d: Delivery, user) -> dict:
    """A delivery as the published post's dialogs read it: delete, edit and comment.

    A preview network the user may not use (``network_available``: a reviewer
    since demoted) offers neither: both read ``not_available_yet``, as the
    edit's POST refuses it 403."""
    from app.services.networks.registry import network_available
    from app.services.publish.live_comment import describe_comment

    out = {**describe(d), "edit_capability": edit_capability(d), "text": live_text(db, d), **describe_comment(db, d)}
    if not network_available(user, d.platform):
        out["capability"] = out["edit_capability"] = out["comment_capability"] = "not_available_yet"
    return out


def _only_account(db: Session, post: Post, connection_id: str) -> bool:
    """Whether ``connection_id`` is every account the post was ever for."""
    from app.services.post_variants import draft_target_ids

    accounts = {str(cid) for (cid,) in db.query(ScheduledPost.social_connection_id).filter(
        ScheduledPost.post_id == post.id).distinct()}
    accounts |= {str(cid) for (cid,) in db.query(PublishTask.social_connection_id).filter(
        PublishTask.post_id == post.id).distinct() if cid}
    accounts |= set(draft_target_ids(post))
    return accounts <= {connection_id}


def _follow(db: Session, d: Delivery, text: str) -> None:
    """Postory's copy follows the edit Facebook took (module docstring)."""
    from app.services.post_variants import (
        canonical_post_parts,
        effective_post_parts,
        has_own_version,
        merge_parts_overrides,
    )

    snapshot = list(d.row.resolved_parts or [])
    if snapshot and isinstance(snapshot[0], dict):
        snapshot[0] = {**snapshot[0], "text": text}
        d.row.resolved_parts = snapshot
    post = db.get(Post, d.row.post_id)
    if post is not None and d.connection is not None:
        connection_id = str(d.connection.id)
        entry = (post.per_connection_settings or {}).get(connection_id)
        if not has_own_version(entry) and _only_account(db, post, connection_id):
            post.content = text
        else:
            parts = effective_post_parts(post, d.connection)
            parts[0] = text
            post.per_connection_settings = merge_parts_overrides(
                post.per_connection_settings, {connection_id: parts},
                canonical_parts=canonical_post_parts(post),
            )
    db.commit()


def platform_edit_state(db: Session, user, post_id) -> list[dict]:
    deliveries = load_deliveries(db, user.id, post_id)
    _require_post(db, user.id, post_id, deliveries)
    return [describe_with_edit(db, d, user) for d in deliveries]


async def request_platform_edit(db: Session, user, post_id, delivery_id, text: str) -> dict:
    """Replace part 1's text of one published delivery on its network, then in Postory.

    403 ``network_not_available`` on a preview network the user may not use;
    422 ``capability_unsupported`` where the account's network does not take an
    edit (or must reconnect first); 409 when the post is no longer live there;
    the network's refusal as the provider raises it. Answers the delivery.
    """
    from app.services.networks.registry import require_network_available

    user_id = user.id
    deliveries = load_deliveries(db, user_id, post_id)
    _require_post(db, user_id, post_id, deliveries)
    d = next((item for item in deliveries if str(item.id) == str(delivery_id)), None)
    if d is None:
        raise DeliveryNotFound(str(delivery_id))
    if d.status not in (PUBLISHED, PARTLY_DELETED) or d.ids[0] in d.done or d.connection is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This post is no longer live there, so it cannot be edited.",
        )
    require_network_available(user, d.platform)
    require_capability(d.connection, "edit_published")
    provider = PROVIDERS[d.platform]
    text = (text or "").strip()
    if not text:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Text cannot be empty")
    from app.services.post_length import post_length

    if post_length(d.platform, text, d.connection) > provider.text.publish_limit(d.connection):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"The text is longer than {provider.network_name} allows.",
        )
    settings = _live_settings(db, d, text)
    db.commit()  # no transaction stays open across the network call
    await provider.edit_post(db, d.connection, d.ids[0], text, settings=settings)
    _follow(db, d, text)
    logger.info("Edited %s delivery %s on %s", d.kind, d.id, d.platform)
    return describe_with_edit(db, d, user)


__all__ = [
    "DeliveryNotFound",
    "PostNotFound",
    "describe_with_edit",
    "platform_edit_state",
    "request_platform_edit",
]
