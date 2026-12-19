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
