"""Two files picked at once are two concurrent `request_upload` calls on one post.

Each read the post's highest position and inserted one past it, unlocked: both read
"none", both rows landed at position 0, and the composer's order was left to chance
(QA: the second file showed first). The post row lock (`lock_post`, the one
`attach_from_library` takes) now serialises them, so the positions are 0 and 1.
"""

from __future__ import annotations

from app.models.post_media import PostMedia
from app.models.user import User
from app.services import media as media_module
from app.services.posts import locking
from tests.factories import make_post
from tests.support.concurrency import RACE_MARKS, committed_user, race, second_session

pytestmark = RACE_MARKS


def test_two_concurrent_uploads_to_one_post_get_distinct_positions(monkeypatch):
    monkeypatch.setattr(media_module, "generate_presigned_upload_url", lambda key, mime: f"https://r2.test/{key}")
    with committed_user() as user:
        with second_session() as session:
            post = make_post(session, session.get(User, user.id))
            session.commit()
            post_id = post.id

        def upload(name):
            def run():
                with second_session() as session:
                    owner = session.get(User, user.id)
                    return media_module.request_upload(session, owner, post_id, name, "image/jpeg", 1024)["media_id"]
            return run

        # Both threads enter the post lock together: neither has read a position
        # yet, so only the lock can order their reads. The seam is the lock itself
        # because request_upload takes it before anything else it calls; a barrier
        # after it never meets (the loser waits on the row lock, the winner on the
        # barrier). request_upload imports lock_post at call time, so the patch holds.
        # The per-user library lock taken next also orders them: red needs both gone.
        result = race(
            upload("a.jpg"), upload("b.jpg"),
            barrier_at=(locking, "lock_post"), barrier_when="before",
        )
        result.raise_unexpected()

        with second_session() as session:
            positions = sorted(
                p for (p,) in session.query(PostMedia.position).filter(PostMedia.post_id == post_id)
            )
        assert positions == [0, 1]
