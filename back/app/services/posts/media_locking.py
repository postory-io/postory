"""Media side-effect fences shared with the draft aggregate transaction."""

from app.models.post import Post
from app.models.post_media import PostMedia
from app.services.posts.locking import lock_post


def lock_posts(db, post_ids) -> None:
    rows = (db.query(Post.id, Post.user_id).filter(Post.id.in_(post_ids))
            .order_by(Post.id).all())
    for post_id, user_id in rows:
        lock_post(db, user_id, post_id)


def owned_media(db, user_id, media_id):
    query = db.query(PostMedia).filter(PostMedia.id == media_id, PostMedia.user_id == user_id)
    media = query.first()
    if media is None:
        return None
    post_id = media.post_id
    if not lock_post(db, user_id, post_id):
        return None
    # Recheck after waiting: a competing deletion or re-home may have won.
    return query.filter(PostMedia.post_id == post_id).populate_existing().first()


def locked_candidates(db, query):
    """Lock cleanup candidates, then re-evaluate expiry/state under those locks."""
    candidates = query.all()
    if not candidates:
        return []
    ids = [row.id for row in candidates]
    lock_posts(db, {row.post_id for row in candidates})
    # Do not include newly eligible rows whose parents were not locked.
    return query.filter(PostMedia.id.in_(ids)).populate_existing().all()
