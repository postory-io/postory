"""Keep the shadow database rows of a chat's posts true after an agent run."""

import logging
from uuid import UUID

logger = logging.getLogger(__name__)


def validate_restored_shadow_posts(posts: list[dict], restored_ids: list[str], user_id: UUID) -> bool:
    """Clear dead or foreign shadow ids after a chat restore; keep valid media."""
    from app.database import get_db
    from app.services.session_shadow import owned_post

    changed = False
    db_gen = get_db()
    db = next(db_gen)
    try:
        restored = set(restored_ids)
        for post in posts:
            if post.get("id") not in restored or not post.get("db_post_id"):
                continue
            if not owned_post(db, user_id, post["db_post_id"]):
                post["db_post_id"] = None
                changed = True
    finally:
        db.close()
    return changed


def sync_thread_shadow_posts(posts: list[dict], thread_ids: list[str], user_id: UUID) -> None:
    """Mirror agent thread edits into user-owned shadow rows before publishing."""
    try:
        from app.database import get_db
        from app.models.post import Post
        from app.services.posts import sync_shadow_thread_text

        db_gen = get_db()
        db = next(db_gen)
        try:
            for pid in thread_ids:
                target = next((p for p in posts if p.get("id") == pid), None)
                if not target or not target.get("db_post_id"):
                    continue
                shadow = (
                    db.query(Post)
                    .filter(Post.id == UUID(target["db_post_id"]), Post.user_id == UUID(str(user_id)))
                    .first()
                )
                if not shadow:
                    continue
                texts = target.get("parts") or [target.get("post", "")]
                sync_shadow_thread_text(db, shadow, texts, UUID(str(user_id)), delays=target.get("part_delays"))
            db.commit()
        finally:
            db.close()
    except Exception:
        logger.error("[RUNNER] Failed to sync thread shadow posts", exc_info=True)
