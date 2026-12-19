"""User-scoped lookup for Studio shadow posts referenced by ADK session state."""

from uuid import UUID

from app.models.post import Post


def owned_post(db, user_id, raw_post_id: str | None) -> Post | None:
    if not raw_post_id:
        return None
    try:
        post_id = UUID(str(raw_post_id))
    except (TypeError, ValueError):
        return None
    return db.query(Post).filter(Post.id == post_id, Post.user_id == user_id).first()
