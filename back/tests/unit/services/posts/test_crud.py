"""The five contracts the posts service layer adds or must not lose.

``app/services/posts/`` was extracted out of ``api/routes/posts.py`` so the MCP
tools and the web routes write drafts through the same code. Three of these cases
are the extraction's own new promises; one is a web bug the move closes, and one
is a data-loss bug in the shared id handling that only a caller omitting a
part's media ids could reach.

* **Replay, not duplicate.** An agent retries a tool call it never saw the
  answer to. Without ``idempotency_key`` that retry is a second draft, and the
  model then edits or publishes the wrong one.
* **Media follows its part, by id.** ``apply_thread_parts`` is an upsert: a
  part's segment id is how its images survive an edit that reorders the thread.
  Match by position instead and part 3's photo lands on part 2.
* **A segment id at ``parts[0]`` is a promotion, not a deletion.** That part
  becomes part 1, so the row goes and its media moves to post level. Read the
  kept ids from ``parts[1:]`` alone and the promoted part's images are cascaded
  away with their stored files.
* **``has_media`` means uploaded.** A ``pending`` row is a presigned URL nobody
  PUT to; it is excluded from the response's media list, so it must not make a
  post count as "with media" either.
* **Nothing changes under a dispatched publisher.** ``PublishTask.post_id`` is
  not a foreign key, so only this guard stands between an edit and a direct
  publish the worker is about to read. ``pending`` counts — the row is written
  and handed to Celery in one breath. ``failed`` does not.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from app.models.post import Post
from app.models.post_media import PostMedia
from app.schemas.post import CreatePostRequest, PartInput, PostListFilters, UpdatePostRequest
from app.services.posts import (
    apply_thread_parts,
    create_post,
    list_posts,
    update_post,
)
from tests.factories import (
    make_post,
    make_post_media,
    make_publish_task,
    make_thread_post,
    make_user,
    make_x_connection,
)

pytestmark = pytest.mark.db


# ─── idempotent create ───────────────────────────────────────────────────────


def test_create_with_a_key_replays_instead_of_making_a_second_draft(db):
    user = make_user(db)
    key = uuid.uuid4()

    first = create_post(
        db, user, CreatePostRequest(content="hello"), created_via="mcp", idempotency_key=key
    )
    second = create_post(
        db,
        user,
        CreatePostRequest(content="hello, again"),
        created_via="mcp",
        idempotency_key=key,
    )

    assert second.replayed is True
    assert second.post.id == first.post.id
    # The replay returns the FIRST draft untouched — a retry is not an edit.
    assert second.post.content == "hello"
    assert db.query(Post).filter(Post.user_id == user.id).count() == 1


def test_create_without_a_key_makes_a_second_draft(db):
    """Two identical composer saves are two drafts: only a key claims a replay."""
    user = make_user(db)
    a = create_post(db, user, CreatePostRequest(content="hello"), created_via="web")
    b = create_post(db, user, CreatePostRequest(content="hello"), created_via="web")

    assert a.replayed is False and b.replayed is False
    assert a.post.id != b.post.id
    assert db.query(Post).filter(Post.user_id == user.id).count() == 2


def test_create_stamps_the_callers_provenance(db):
    user = make_user(db)
    created = create_post(db, user, CreatePostRequest(content="x"), created_via="chat")
    assert created.post.created_via == "chat"


def test_one_key_per_user_not_per_install(db):
    """The unique index is (user_id, key): two users may mint the same UUID."""
    a, b = make_user(db), make_user(db)
    key = uuid.uuid4()

    one = create_post(
        db, a, CreatePostRequest(content="a"), created_via="mcp", idempotency_key=key
    )
    two = create_post(
        db, b, CreatePostRequest(content="b"), created_via="mcp", idempotency_key=key
    )

    assert one.replayed is False and two.replayed is False
    assert one.post.id != two.post.id


# ─── parts re-home media by part id ──────────────────────────────────────────


def test_apply_thread_parts_keeps_each_parts_media_across_a_reorder(db):
    user = make_user(db)
    post = make_thread_post(db, user, parts=["one", "two", "three"])
    seg_two, seg_three = sorted(post.segments, key=lambda s: s.position)
    m_two = make_post_media(db, post, segment_id=seg_two.id)
    m_three = make_post_media(db, post, segment_id=seg_three.id)
    db.flush()

    # The composer sends the parts swapped, each carrying ITS OWN segment id and
    # media ids — the shape the thread editor really posts.
    apply_thread_parts(
        db,
        post,
        [
            PartInput(content="one"),
            PartInput(id=seg_three.id, content="three", media_ids=[m_three.id]),
            PartInput(id=seg_two.id, content="two", media_ids=[m_two.id]),
        ],
        user.id,
    )
    db.flush()
    db.refresh(m_two)
    db.refresh(m_three)

    assert m_three.segment_id == seg_three.id
    assert m_two.segment_id == seg_two.id
    ordered = sorted(post.segments, key=lambda s: s.position)
    assert [s.content for s in ordered] == ["three", "two"]


def test_apply_thread_parts_keeps_the_media_of_a_part_promoted_to_part_one(db):
    """Part 2 becomes part 1: the segment row goes, its media goes to post level.

    ``incoming_ids`` was read from ``parts[1:]``, so a segment id at ``parts[0]``
    looked like a part that had vanished — the delete cascaded its PostMedia rows
    and their ``r2_key``s went to the orphan list, destroying the stored files.
    The web composer's ``movePart`` hid it (it re-lists every part's media ids,
    and a re-listed id is re-homed before the delete); a caller that omits the
    list, as MCP's ``update_draft`` may, had nothing holding the media back.
    """
    user = make_user(db)
    post = make_thread_post(db, user, parts=["one", "two"])
    segment = sorted(post.segments, key=lambda s: s.position)[0]
    media_id = make_post_media(db, post, segment_id=segment.id).id
    db.flush()

    # The promoted part carries its own segment id and lists no media.
    apply_thread_parts(db, post, [PartInput(id=segment.id, content="two")], user.id)
    db.flush()
    db.refresh(post)

    survivor = db.query(PostMedia).filter(PostMedia.id == media_id).one_or_none()
    assert survivor is not None, "the promoted part's media was deleted"
    assert survivor.segment_id is None  # post level — part 1's own media
    assert post.content == "two" and list(post.segments) == []
    # And nothing was queued for deletion in R2 either.
    assert db.info.get("posts.parts.pending_r2_keys", []) == []


def test_apply_thread_parts_keeps_kept_media_the_segment_collection_cannot_see(db):
    """A dropped part whose image the caller KEPT, when ``seg.media`` is stale.

    ``PostSegment.media`` is ``lazy="selectin"``, so the collection is whatever
    was true when the segment was loaded — empty for every ``PostMedia`` row
    created with ``segment_id`` set outside it, which is exactly what
    ``media_from_url`` does. Reading the detach loop off that collection made the
    detach a no-op, the FK cascade then deleted the row on ``db.delete(seg)``,
    and the guard on the orphan list never saw the key either: the file the
    caller explicitly re-listed was gone, with no way back.
    """
    user = make_user(db)
    post = make_thread_post(db, user, parts=["one", "two", "three"])
    seg_two, seg_three = sorted(post.segments, key=lambda s: s.position)
    # The collection as a caller that read the segments first holds it: empty.
    assert list(seg_two.media) == []
    media_id = make_post_media(db, post, segment_id=seg_two.id).id
    db.flush()

    # Part 2 is dropped and its image is kept — re-listed on part 1.
    apply_thread_parts(
        db,
        post,
        [
            PartInput(content="one", media_ids=[media_id]),
            PartInput(id=seg_three.id, content="three"),
        ],
        user.id,
    )
    db.flush()

    survivor = db.query(PostMedia).filter(PostMedia.id == media_id).one_or_none()
    assert survivor is not None, "the kept media was cascaded away with the part"
    assert survivor.segment_id is None  # post level — part 1's own media
    # And its stored file was never queued for deletion.
    assert db.info.get("posts.parts.pending_r2_keys", []) == []


# ─── has_media ───────────────────────────────────────────────────────────────


def test_has_media_counts_uploaded_media_only(db):
    user = make_user(db)
    with_media = make_post(db, user, content="has an image")
    make_post_media(db, with_media, status="uploaded")
    only_pending = make_post(db, user, content="presigned, never PUT")
    make_post_media(db, only_pending, status="pending")
    bare = make_post(db, user, content="text only")
    db.flush()

    yes = {p.id for p, _ in list_posts(db, user, PostListFilters(has_media=True)).rows}
    no = {p.id for p, _ in list_posts(db, user, PostListFilters(has_media=False)).rows}
    unfiltered = {p.id for p, _ in list_posts(db, user, PostListFilters()).rows}

    assert yes == {with_media.id}
    assert no == {only_pending.id, bare.id}
    assert unfiltered == {with_media.id, only_pending.id, bare.id}


def test_created_via_filters_the_page(db):
    user = make_user(db)
    create_post(db, user, CreatePostRequest(content="by hand"), created_via="web")
    agent = create_post(db, user, CreatePostRequest(content="by agent"), created_via="mcp")

    rows = list_posts(db, user, PostListFilters(created_via="mcp")).rows
    assert [p.id for p, _ in rows] == [agent.post.id]


# ─── mid-publish refusal ─────────────────────────────────────────────────────


@pytest.mark.parametrize("task_status", ["pending", "publishing"])
def test_update_is_refused_while_a_direct_publish_is_in_flight(db, task_status):
    user = make_user(db)
    conn = make_x_connection(db, user)
    post = make_post(db, user, content="what the worker is about to read")
    make_publish_task(db, user, post=post, connection=conn, status=task_status)
    db.flush()

    with pytest.raises(HTTPException) as exc:
        update_post(db, user, post.id, UpdatePostRequest(content="edited"))

    assert exc.value.status_code == 409
    # The guard runs before the first assignment, so the draft is untouched —
    # there is no half-applied edit to roll back.
    assert post.content == "what the worker is about to read"


@pytest.mark.parametrize("task_status", ["success", "failed"])
def test_a_settled_publish_task_does_not_block_the_next_edit(db, task_status):
    user = make_user(db)
    conn = make_x_connection(db, user)
    post = make_post(db, user, content="old")
    make_publish_task(db, user, post=post, connection=conn, status=task_status)
    db.flush()

    updated, _ = update_post(db, user, post.id, UpdatePostRequest(content="new"))
    assert updated.content == "new"


def test_another_users_publish_task_does_not_block_this_edit(db):
    """The guard is user-scoped, and ``post_id`` is not a foreign key — a
    free-standing row carrying this post's id must not freeze someone else's
    draft."""
    user, stranger = make_user(db), make_user(db)
    post = make_post(db, user, content="old")
    make_publish_task(db, stranger, post_id=post.id, status="pending")
    db.flush()

    updated, _ = update_post(db, user, post.id, UpdatePostRequest(content="new"))
    assert updated.content == "new"
