"""Tests for POST /api/posts/{id}/duplicate — clone a post into a new draft."""

import uuid

from sqlalchemy.orm import Session
from starlette.testclient import TestClient

from app.models.post import Post
from app.models.user import User
from tests.factories import auth_headers, make_post, make_post_segment, make_user


def test_duplicate_single_post_resets_status_to_draft(client: TestClient, db: Session):
    user = make_user(db)
    src = make_post(
        db, user, content="original post body", status="archived", topic_tag="growth"
    )

    resp = client.post(f"/api/posts/{src.id}/duplicate", headers=auth_headers(user))

    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["id"] != str(src.id)
    assert body["status"] == "draft"
    assert body["content"] == "original post body"
    assert body["topic_tag"] == "growth"


def test_duplicate_thread_post_copies_segments(client: TestClient, db: Session):
    user = make_user(db)
    src = make_post(db, user, content="part one", status="published", is_thread=True)
    make_post_segment(db, src, content="part two", position=1)

    resp = client.post(f"/api/posts/{src.id}/duplicate", headers=auth_headers(user))

    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["id"] != str(src.id)
    assert body["status"] == "draft"
    assert body["is_thread"] is True
    assert body["content"] == "part one"
    assert len(body["segments"]) == 1
    assert body["segments"][0]["content"] == "part two"


def test_duplicate_returns_404_for_unknown_post(client: TestClient, db: Session):
    user = make_user(db)

    resp = client.post(f"/api/posts/{uuid.uuid4()}/duplicate", headers=auth_headers(user))

    assert resp.status_code == 404


def test_duplicate_rejects_other_users_post(
    client: TestClient, db: Session, second_user: User
):
    user = make_user(db)
    src = make_post(db, second_user, content="not yours", status="draft")

    resp = client.post(f"/api/posts/{src.id}/duplicate", headers=auth_headers(user))

    # 404, not 403: the route must not confirm that the row exists.
    assert resp.status_code == 404
    assert db.query(Post).filter(Post.user_id == user.id).count() == 0
    assert [p.id for p in db.query(Post).filter(Post.user_id == second_user.id).all()] == [
        src.id
    ]


def test_duplicate_keeps_the_source_labels(client: TestClient, db: Session):
    from app.models.post_label import PostLabel, PostLabelLink

    user = make_user(db)
    src = make_post(db, user, content="filed post", status="published")
    launch = PostLabel(user_id=user.id, name="Launch", color="spot")
    promo = PostLabel(user_id=user.id, name="Promo", color="run")
    db.add_all([launch, promo])
    db.flush()
    db.add_all([PostLabelLink(post_id=src.id, label_id=launch.id), PostLabelLink(post_id=src.id, label_id=promo.id)])
    db.flush()

    resp = client.post(f"/api/posts/{src.id}/duplicate", headers=auth_headers(user))

    assert resp.status_code == 201, resp.text
    dup_id = uuid.UUID(resp.json()["id"])
    linked = {row.label_id for row in db.query(PostLabelLink).filter(PostLabelLink.post_id == dup_id)}
    assert linked == {launch.id, promo.id}
    # The source keeps its own links.
    assert db.query(PostLabelLink).filter(PostLabelLink.post_id == src.id).count() == 2


def test_duplicate_of_an_unlabelled_post_has_no_labels(client: TestClient, db: Session):
    from app.models.post_label import PostLabelLink

    user = make_user(db)
    src = make_post(db, user, content="plain post", status="draft")
    resp = client.post(f"/api/posts/{src.id}/duplicate", headers=auth_headers(user))
    assert resp.status_code == 201, resp.text
    assert db.query(PostLabelLink).filter(PostLabelLink.post_id == uuid.UUID(resp.json()["id"])).count() == 0


def _thread_with_everything(db: Session, user, **extra):
    src = make_post(
        db, user, content="part one", status="published", is_thread=True, first_comment="link in here",
        first_comment_delay_seconds=120, plug_min_likes=10, plug_window_minutes=60, plug_reply="More", **extra,
    )
    make_post_segment(db, src, content="part two", position=1).delay_seconds = 600
    make_post_segment(db, src, content="part three", position=2)
    db.commit()
    return src


def _grant(db: Session, user) -> uuid.UUID:
    from app.mcp.oauth_provider import MCP_SCOPES
    from app.models.mcp_oauth import McpOAuthGrant

    grant = McpOAuthGrant(
        user_id=user.id, client_id=f"dup-{uuid.uuid4().hex[:8]}", scopes=list(MCP_SCOPES),
        token_version=user.token_version or 0,
    )
    db.add(grant)
    db.flush()
    return grant.id


def test_duplicate_keeps_the_comment_the_waits_and_the_auto_plug(client: TestClient, db: Session):
    user = make_user(db)
    src = _thread_with_everything(db, user)

    resp = client.post(f"/api/posts/{src.id}/duplicate", headers=auth_headers(user))

    assert resp.status_code == 201, resp.text
    copy = db.get(Post, uuid.UUID(resp.json()["id"]))
    db.refresh(copy)
    assert (copy.first_comment, copy.first_comment_delay_seconds) == ("link in here", 120)
    assert [s.delay_seconds for s in sorted(copy.segments, key=lambda s: s.position)] == [600, None]
    assert (copy.plug_min_likes, copy.plug_window_minutes, copy.plug_reply, copy.plug_mcp_grant_id) == (
        10, 60, "More", None)


def test_an_apps_plug_is_copied_only_while_the_app_may_publish(db: Session):
    from datetime import datetime, timezone

    from app.models.mcp_oauth import McpOAuthGrant
    from app.services.posts.duplicate import duplicate_post

    user = make_user(db)
    owner, caller = _grant(db, user), _grant(db, user)
    src = _thread_with_everything(db, user, plug_mcp_grant_id=owner)
    key = uuid.uuid4()

    first = duplicate_post(db, user, src.id, idempotency_key=key, mcp_grant_id=caller)
    # Its setter stays its owner, never the app that made the copy.
    assert (first.post.plug_min_likes, first.post.plug_mcp_grant_id, first.post.mcp_grant_id) == (10, owner, caller)

    db.get(McpOAuthGrant, owner).revoked_at = datetime.now(timezone.utc)
    db.commit()
    without = duplicate_post(db, user, src.id).post
    assert (without.plug_min_likes, without.plug_reply, without.plug_mcp_grant_id) == (None, None, None)
    assert without.first_comment == "link in here"

    again = duplicate_post(db, user, src.id, idempotency_key=key, mcp_grant_id=caller)
    assert again.replayed and again.post.id == first.post.id and again.part_count == 3
