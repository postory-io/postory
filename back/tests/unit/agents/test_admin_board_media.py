"""An admin's read-only chat shows the owner's media on its board posts.

The session's GET, for a non-owner (admin) read only, returns the media on each post its board
names — read under the session owner, limited to those posts — so the cards never call the
owner-only ``/api/posts/{id}/media`` and ``/api/posts/{id}`` under the admin's id.
"""
from datetime import datetime, timezone

import pytest

from app.schemas.session import SessionPost, SessionPostPlacement
from app.services.sessions.board_media import board_post_ids, read_board_media
from tests.factories import make_post, make_scheduled_post, make_user, make_x_connection
from tests.factories.adk_sessions import adk_text_event, fake_adk  # noqa: F401  (fixture import)
from tests.factories.posts import make_post_media, make_post_segment
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

TS = 1_700_000_000.0
NOW = datetime.now(timezone.utc)


def _board(db, owner):
    """A shadow with an image and a video, and a saved thread draft whose part 2 holds an image."""
    shadow = make_post(db, owner, status="session_shadow")
    image = make_post_media(db, shadow, position=0, public_url="https://cdn.test/a.png")
    video = make_post_media(db, shadow, media_type="video", position=1, public_url="https://cdn.test/b.mp4")
    make_post_media(db, shadow, position=2, status="pending")  # an upload not landed: never shown
    thread = make_post(db, owner, content="part one", is_thread=True)
    seg = make_post_segment(db, thread, content="part two", position=1)
    part2 = make_post_media(db, thread, position=0, segment_id=seg.id, public_url="https://cdn.test/c.png")
    x = make_x_connection(db, owner)
    later = make_scheduled_post(db, owner, thread, x, scheduled_at=datetime(2031, 1, 2, tzinfo=timezone.utc))
    sooner = make_scheduled_post(db, owner, thread, x, scheduled_at=datetime(2031, 1, 1, tzinfo=timezone.utc))
    db.commit()
    return {"shadow": shadow, "image": image, "video": video, "thread": thread, "seg": seg, "part2": part2,
            "rows": [sooner, later]}


def _post(pid, **kw):
    return SessionPost(id=pid, post="x", created_at=NOW, updated_at=NOW, **kw)


def test_media_is_the_owners_for_the_boards_posts_only(db):
    owner = make_user(db)
    d = _board(db, owner)
    unnamed = make_post(db, owner)  # the owner's post no card of this board names
    make_post_media(db, unnamed)
    stranger = make_user(db)
    foreign = make_post(db, stranger)  # another user's post under a named id
    make_post_media(db, foreign)
    db.commit()
    posts = [
        _post("p1", db_post_id=str(d["shadow"].id)),
        _post("p2", db_post_id="not-a-uuid", saved_draft_id=str(d["thread"].id), is_thread=True),
        _post("p3", db_post_id=str(foreign.id)),
    ]
    out = {b.post_id: b for b in read_board_media(str(owner.id), posts)}
    assert set(out) == {str(d["shadow"].id), str(d["thread"].id)}
    shadow = out[str(d["shadow"].id)]
    # As GET /api/posts/{id}/media gives it: landed files in order, their stored URLs.
    assert [(str(m.id), m.public_url) for m in shadow.media] == [
        (str(d["image"].id), "https://cdn.test/a.png"), (str(d["video"].id), "https://cdn.test/b.mp4")]
    thread = out[str(d["thread"].id)]
    # As GET /api/posts/{id} gives a thread's parts: part 1 has none, part 2 its own image.
    assert thread.content == "part one" and thread.part_media == []
    assert [(str(s.id), s.content, [str(m.id) for m in s.media]) for s in thread.segments] == [
        (str(d["seg"].id), "part two", [str(d["part2"].id)])]
    # Its deliveries as GET /api/v1/scheduled-posts?post_id= lists them to the owner, earliest first.
    assert [str(r.id) for r in thread.scheduled_posts] == [str(r.id) for r in d["rows"]]
    assert shadow.scheduled_posts == []
    # Another user's row on a named post is never read (its post is not the owner's).
    make_scheduled_post(db, stranger, foreign, make_x_connection(db, stranger))
    db.commit()
    assert str(foreign.id) not in {b.post_id for b in read_board_media(str(owner.id), posts)}
    # Read as another user: none of the owner's media.
    assert read_board_media(str(stranger.id), posts[:2]) == []


def test_board_ids_are_each_cards_candidates():
    a, b, c = ("00000000-0000-0000-0000-00000000000%d" % i for i in (1, 2, 3))
    posts = [_post("p1", db_post_id=a, saved_draft_id=b,
                   placement=SessionPostPlacement(state="queued", post_id=c)),
             _post("p2", db_post_id=a), _post("p3", db_post_id=None, saved_draft_id="junk")]
    assert [str(i) for i in board_post_ids(posts)] == [a, b, c]
    assert read_board_media(None, posts) == [] and read_board_media(a, []) == []


