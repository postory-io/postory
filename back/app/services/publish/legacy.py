"""Synchronous connector publication: policy, one send, then durable metering.

The older accounts endpoints keep their HTTP contract while sharing the same
platform dispatcher as queued publication. They do not create a worker task.
"""

from uuid import uuid4

from fastapi import HTTPException, status

from app.models.post import Post
from app.models.publish_task import PublishTask
from app.services import plan_limits, publish_credits, x_post_quota
from app.services.publish.delivery import publish_part


def require_own_post(db, user, post_id) -> None:
    """404 on a post that belongs to someone else — BEFORE any limit check.

    Ordering, not politeness. A limit gate that runs first answers 429 for a
    foreign post id and 404 for a nonexistent one, which turns the publish
    endpoint into an oracle for "does this post id exist in someone's account".
    Pinned by `test_tenant_isolation_publish.py`, which is where it was caught:
    the per-cycle publish cap used to have enough headroom on every plan that
    the wrong order never showed, and the per-publish credit charge removed that
    headroom on Free.

    A post id that matches nothing is left alone — the publish services raise
    their own 404 for it, and answering here would only duplicate that.
    """
    if not post_id:
        return
    post = db.query(Post).filter(Post.id == post_id).first()
    if post is not None and post.user_id != user.id:
        raise HTTPException(status_code=404, detail="Post not found")


def meter_direct_publish(db, user, *, connection_id, platform, post_id, price=None, text="", delivery_id=None) -> None:
    """Record a successful direct publish so it counts against the per-cycle
    direct-publish cap, matching POST /publish-tasks. Without this, these legacy
    synchronous publish endpoints bypass the plan limit entirely.

    Also where these endpoints pay their publish credit. They never go through
    ``publish_post_task``, so the worker-side charge would miss them entirely —
    and a free user would get unlimited publishing simply by using the older
    route.
    """
    row = PublishTask(
        id=delivery_id or uuid4(),
        user_id=user.id,
        # post_id is a bare (non-FK) UUID; a session-only publish has none, so
        # synthesize one solely to satisfy NOT NULL — this is only a meter row.
        post_id=post_id or uuid4(),
        social_connection_id=connection_id,
        platform=platform,
        status="success",
        confirmed_settings={**(price or publish_credits.publication_price(user, platform=platform, parts=[text])),
                            "publish_price_frozen": True},
        resolved_parts=[{"text": text, "media_ids": []}],
    )
    db.add(row)
    db.commit()
    # After the commit: the post is already live on the platform by now, so the
    # charge is bookkeeping and must never be what fails the request.
    publish_credits.charge_publish(db, user, publish_task_id=row.id)


async def publish_legacy(
    db, user, *, platform, connection_id, text, post_id=None, topic_tag=None,
    is_ghost=False,
) -> dict:
    """Preserve the legacy refusal order and charge only after one real send."""
    plan_limits.require_connection_active(db, user, connection_id)
    require_own_post(db, user, post_id)
    from app.services.networks.registry import require_publishing_enabled

    require_publishing_enabled(platform)
    if platform == "x" and post_id:
        post = db.query(Post).filter(Post.id == post_id).first()
        if post is not None:
            if getattr(post, "reply_to_platform_post_id", None):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        "This post answers a reply, so it has to be published "
                        "from the composer or an AI app."
                    ),
                )
            from app.models.social_connection import SocialConnection
            from app.services.publish_media_preflight import validate_publish_media

            connection = db.query(SocialConnection).filter(
                SocialConnection.id == connection_id,
                SocialConnection.user_id == user.id,
                SocialConnection.platform == "x",
            ).first()
            if connection is not None:
                validate_publish_media(db, post, [connection])
    plan_limits.check_direct_publishes_limit(db, user)
    delivery_id = uuid4()
    price = publish_credits.reserve_direct(db, user, platform=platform, parts=[text], delivery_id=delivery_id)
    try:
        result = await publish_part(
            db, platform=platform, user_id=user.id, connection_id=connection_id,
            text=text, post_id=post_id, media_ids=None, reply_to=None, is_first=True,
            topic_tag=topic_tag, is_ghost=is_ghost, finish_prepare=db.commit,
        )
    except Exception:
        db.rollback()
        x_post_quota.failed(db, x_post_quota.PUBLISH_TASK, delivery_id)
        db.commit()
        raise
    meter_direct_publish(
        db, user, connection_id=connection_id, platform=platform, post_id=post_id,
        price=price, text=text, delivery_id=delivery_id,
    )
    if platform == "x":
        from app.services.x_data import writeback

        writeback.record_single_publish(
            db, user_id=user.id, connection_id=connection_id,
            post_id=post_id, text=text, result=result,
        )
    return result
