"""Lock a post aggregate before reading state that authorizes a mutation.

The parent row lock serializes ordinary post UPDATE/DELETE writers and blocks
new FK-linked segments/media until commit. Existing child rows are locked too:
media-only changes do not necessarily update the parent timestamp. No advisory
lock protocol is required of the web media routes or background writers.
"""

from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.post_segment import PostSegment


def lock_post(db: Session, user_id, post_id) -> bool:
    # Select scalar columns: Post.media is eager-joined and PostgreSQL cannot
    # lock the nullable side of that outer join. Refresh the ORM view only
    # after all aggregate rows are locked, in get_post(for_update=True).
    found = (
        db.query(Post.id)
        .filter(Post.id == post_id, Post.user_id == user_id)
        .with_for_update()
        .first()
    )
    if found is None:
        return False
    for model in (PostSegment, PostMedia):
        (
            db.query(model.id)
            .filter(model.post_id == post_id)
            .order_by(model.id)
            .with_for_update()
            .all()
        )
    return True
