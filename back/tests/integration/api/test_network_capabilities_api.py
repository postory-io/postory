"""What a network takes, refused at save over the posts API.

LinkedIn takes no first comment and no thread parts (its registry entry):

* a shared first comment on a post for X and LinkedIn is saved — X sends it,
  LinkedIn's delivery plan has none;
* the comment is refused (422 ``capability_unsupported``) when no account of
  the post takes one, as LinkedIn's own comment, and when an edit leaves a
  commented post for LinkedIn only;
* several shared parts are saved for X and LinkedIn (LinkedIn needs its own
  one-part version before it can be scheduled), refused (400
  ``multipart_unsupported``) for LinkedIn alone, and LinkedIn's own version of
  several parts is refused.
"""

import pytest

from app.models.post import Post
from app.models.social_connection import SocialConnection
from app.services.post_delivery_validation import collect_part_issues
from app.services.post_plan import delivery_texts
from tests.factories import make_linkedin_connection, make_x_connection

pytestmark = pytest.mark.db


def _h(token):
    return {"Authorization": f"Bearer {token}"}


def _accounts(db, user):
    return make_x_connection(db, user, subscription_type="Premium"), make_linkedin_connection(db, user)


def test_a_shared_comment_goes_only_to_the_accounts_that_take_one(client, user_token, test_user, db):
    x, linkedin = _accounts(db, test_user)
    resp = client.post(
        "/api/posts",
        json={
            "content": "hello",
            "social_connection_id": str(linkedin.id),
            "first_comment": "the link",
            "target_connection_ids": [str(linkedin.id), str(x.id)],
        },
        headers=_h(user_token),
    )
    assert resp.status_code == 201, resp.text
    post = db.get(Post, resp.json()["id"])
    assert [t.kind for t in delivery_texts(db, post, x)] == ["thread", "comment"]
    assert [t.kind for t in delivery_texts(db, post, linkedin)] == ["thread"]
    # Neither delivery is refused for it.
    for conn in (x, linkedin):
        assert collect_part_issues(post, conn, delivery_texts(db, post, conn)) == []


def test_a_comment_on_a_linkedin_only_post_is_refused_with_its_code(client, user_token, test_user, db):
    _x, linkedin = _accounts(db, test_user)
    resp = client.post(
        "/api/posts",
        json={"content": "hello", "social_connection_id": str(linkedin.id), "first_comment": "c"},
        headers=_h(user_token),
    )
    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert body["code"] == "capability_unsupported"
    assert body["network"] == "linkedin"
    assert body["capability"] == "first_comment"
    assert body["capability_state"] == "unsupported"
    assert body["connection_id"] == str(linkedin.id)
    assert body["detail"] == "LinkedIn doesn't allow a first comment"
    assert db.query(Post).filter(Post.user_id == test_user.id).count() == 0


def test_linkedins_own_comment_is_refused(client, user_token, test_user, db):
    x, linkedin = _accounts(db, test_user)
    resp = client.post(
        "/api/posts",
        json={
            "content": "hello",
            "social_connection_id": str(x.id),
            "target_connection_ids": [str(x.id), str(linkedin.id)],
            "connection_comment_overrides": {str(linkedin.id): "only for linkedin"},
        },
        headers=_h(user_token),
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "capability_unsupported"
    assert resp.json()["connection_id"] == str(linkedin.id)


def test_an_edit_leaving_a_commented_post_for_linkedin_alone_is_refused(client, user_token, test_user, db):
    x, linkedin = _accounts(db, test_user)
    created = client.post(
        "/api/posts",
        json={
            "content": "hello",
            "social_connection_id": str(x.id),
            "first_comment": "c",
            "target_connection_ids": [str(x.id), str(linkedin.id)],
        },
        headers=_h(user_token),
    )
    assert created.status_code == 201, created.text
    refused = client.put(
        f"/api/posts/{created.json()['id']}",
        json={"social_connection_id": str(linkedin.id), "target_connection_ids": [str(linkedin.id)]},
        headers=_h(user_token),
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "capability_unsupported"


def test_shared_parts_are_saved_for_x_and_linkedin_but_not_for_linkedin_alone(
    client, user_token, test_user, db
):
    x, linkedin = _accounts(db, test_user)
    parts = [{"content": "one"}, {"content": "two"}]
    mixed = client.post(
        "/api/posts",
        json={
            "content": "one", "parts": parts,
            "social_connection_id": str(linkedin.id),
            "target_connection_ids": [str(linkedin.id), str(x.id)],
        },
        headers=_h(user_token),
    )
    assert mixed.status_code == 201, mixed.text
    # LinkedIn goes out with part 1 (was the "needs its own version"): no gate refuses it.
    post = db.get(Post, mixed.json()["id"])
    assert delivery_texts(db, post, linkedin) == ["one"]
    assert collect_part_issues(post, linkedin, delivery_texts(db, post, linkedin)) == []

    alone = client.post(
        "/api/posts",
        json={"content": "one", "parts": parts, "social_connection_id": str(linkedin.id)},
        headers=_h(user_token),
    )
    assert alone.status_code == 400, alone.text
    assert alone.json()["code"] == "multipart_unsupported"
    assert alone.json()["network"] == "linkedin"


def test_linkedins_own_version_of_several_parts_is_refused(client, user_token, test_user, db):
    x, linkedin = _accounts(db, test_user)
    resp = client.post(
        "/api/posts",
        json={
            "content": "one",
            "social_connection_id": str(x.id),
            "target_connection_ids": [str(x.id), str(linkedin.id)],
            "connection_parts_overrides": {str(linkedin.id): [{"content": "a"}, {"content": "b"}]},
        },
        headers=_h(user_token),
    )
    assert resp.status_code == 400, resp.text
    assert resp.json()["code"] == "multipart_unsupported"
    assert resp.json()["connection_id"] == str(linkedin.id)


def test_linkedins_own_one_part_version_clears_the_gate(client, user_token, test_user, db):
    x, linkedin = _accounts(db, test_user)
    resp = client.post(
        "/api/posts",
        json={
            "content": "one", "parts": [{"content": "one"}, {"content": "two"}],
            "social_connection_id": str(x.id),
            "target_connection_ids": [str(x.id), str(linkedin.id)],
            "connection_content_overrides": {str(linkedin.id): "one post for linkedin"},
        },
        headers=_h(user_token),
    )
    assert resp.status_code == 201, resp.text
    post = db.get(Post, resp.json()["id"])
    conn = db.get(SocialConnection, linkedin.id)
    assert collect_part_issues(post, conn, delivery_texts(db, post, conn)) == []
