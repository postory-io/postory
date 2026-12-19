"""Send one resolved part through its network provider (``services/networks``).

Direct and scheduled tasks own their checkpoints, retry policy and settlement.
The platform argument mapping is each provider's ``publish_part``; providers
import their connector facade at call time, so loading a task does not eagerly
load every connector and tests that patch a facade by string keep working.
"""

from collections.abc import Callable
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session


async def publish_part(
    db: Session,
    *,
    platform: str,
    user_id: UUID | str,
    connection_id: UUID | str,
    text: str,
    post_id: UUID | str | None,
    media_ids: list[UUID] | None,
    reply_to: str | None,
    is_first: bool,
    topic_tag: str | None = None,
    community_id: str | None = None,
    share_with_followers: bool = True,
    is_ghost: bool = False,
    network_settings: dict | None = None,
    delivery_row: dict | None = None,
    before_send: Callable[[], None] | None = None,
    finish_prepare: Callable[[], None] | None = None,
    alt_texts: dict | None = None,
) -> dict:
    """Send exactly one part; propagate the provider's result or exception.

    ``text`` is already resolved by the caller (including X reply mention
    handling). First-part options never leak onto a continuation.
    ``network_settings`` is the delivery's frozen network settings for its
    first part (``services/post_plan``); None lets the provider read the post.
    ``alt_texts`` is the part's frozen alt texts (a confirmed delivery); None
    sends each attachment's live alt text. ``delivery_row`` names the delivery
    row to an async provider (``async_delivery.row_settings``).
    X alone has
    a second authority check after its potentially slow media upload.

    Real task/legacy use cases pass their own ``db.commit`` as
    ``finish_prepare``: X/Threads call it only after snapshotting prepared facts
    and again after a final authority read. The dispatcher never infers whether
    someone else's transaction can be committed or rolled back.
    """
    from app.services.networks.base import PartRequest
    from app.services.networks.registry import get_provider

    provider = get_provider(platform)
    if provider.release != "public":
        _require_network_open(db, user_id, platform)
    if is_first:
        # An attachment whose file expired refuses the whole delivery before
        # part 1 goes, as the preflight does: sent, the part would go out
        # without it.
        from app.services.publish_media_preflight import require_unexpired_media

        require_unexpired_media(
            db, post_id=post_id, connection_id=connection_id,
            platform=platform, is_ghost=is_ghost,
        )
    # Audio its network does not take never reaches a connector.
    from app.services.publish_media_networks import require_sendable_audio

    require_sendable_audio(db, platform=platform, user_id=user_id, post_id=post_id if is_first else None,
                           media_ids=media_ids)
    return await provider.publish_part(db, PartRequest(
        user_id=user_id,
        connection_id=connection_id,
        text=text,
        post_id=post_id,
        media_ids=media_ids,
        reply_to=reply_to,
        is_first=is_first,
        settings={
            "topic_tag": topic_tag,
            "community_id": community_id,
            "share_with_followers": share_with_followers,
            "is_ghost": is_ghost,
            **(delivery_row or {}),
            **({"network_settings": network_settings} if network_settings is not None else {}),
        },
        before_send=before_send,
        finish_prepare=finish_prepare,
        alt_texts=alt_texts,
    ))


def _require_network_open(db: Session, user_id: UUID | str, platform: str) -> None:
    """Refuse a send to a network in preview for an owner it is not open to
    (``registry.network_available``: admins and app reviewers): 403
    ``network_not_available``, its row's ``failure_code`` ``unsupported_platform``
    — Postory does not publish there for this user — so it is never retried nor
    taken for a broken grant (``tasks/publisher/failures``)."""
    from app.models.user import User
    from app.services import publish_failure_codes as failure_codes
    from app.services.networks.registry import require_network_available

    user = db.get(User, user_id if isinstance(user_id, UUID) else UUID(str(user_id)))
    try:
        require_network_available(user, platform)
    except HTTPException as exc:
        raise failure_codes.with_failure_code(exc, failure_codes.UNSUPPORTED_PLATFORM) from None
