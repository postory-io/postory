"""Post labels on the web: the user's labels, a post's labels,
the limits (50 per user, 10 per post), the owner scope (another user's label
or post is a 404) and the post read carrying ``labels``."""

from __future__ import annotations

import pytest

from app.models.post_label import (
    DEFAULT_LABEL_COLOR,
    LABEL_COLORS,
    MAX_LABELS_PER_POST,
    MAX_LABELS_PER_USER,
    PostLabel,
    PostLabelLink,
)
from app.schemas.post import PostListFilters
from app.services import post_labels
from app.services.posts.listing import list_posts
from tests.factories import auth_headers, make_post, make_user

pytestmark = pytest.mark.db

LABELS = "/api/post-labels"


def _post_labels(post_id, label_id=None) -> str:
    base = f"/api/posts/{post_id}/labels"
    return f"{base}/{label_id}" if label_id else base


def _make(client, headers, name, color=None):
    body = {"name": name} | ({"color": color} if color else {})
    return client.post(LABELS, json=body, headers=headers)


def test_crud_and_the_palette(client, db):
    user = make_user(db)
    headers = auth_headers(user)

    made = _make(client, headers, "  Launch ", "spot")
    assert made.status_code == 201, made.text
    label = made.json()
    assert label["name"] == "Launch" and label["color"] == "spot"
    plain = _make(client, headers, "ideas").json()
    assert plain["color"] == DEFAULT_LABEL_COLOR

    listed = client.get(LABELS, headers=headers).json()
    assert [lab["name"] for lab in listed["labels"]] == ["ideas", "Launch"]
    assert listed["colors"] == list(LABEL_COLORS)
    assert listed["default_color"] == DEFAULT_LABEL_COLOR

    renamed = client.patch(f"{LABELS}/{label['id']}", json={"name": "Big launch"}, headers=headers)
    assert renamed.status_code == 200, renamed.text
    assert renamed.json() == {"id": label["id"], "name": "Big launch", "color": "spot"}
    recoloured = client.patch(f"{LABELS}/{label['id']}", json={"color": "run"}, headers=headers)
    assert recoloured.json()["color"] == "run" and recoloured.json()["name"] == "Big launch"

    assert client.delete(f"{LABELS}/{label['id']}", headers=headers).status_code == 204
    assert [lab["name"] for lab in client.get(LABELS, headers=headers).json()["labels"]] == ["ideas"]


def test_names_are_unique_per_user_case_insensitively(client, db):
    user, other = make_user(db), make_user(db)
    headers = auth_headers(user)
    first = _make(client, headers, "Launch").json()

    dup = _make(client, headers, "LAUNCH")
    assert dup.status_code == 409
    assert dup.json()["code"] == post_labels.LABEL_NAME_TAKEN
    second = _make(client, headers, "promo").json()
    clash = client.patch(f"{LABELS}/{second['id']}", json={"name": "launch"}, headers=headers)
    assert clash.status_code == 409 and clash.json()["code"] == post_labels.LABEL_NAME_TAKEN
    # Re-casing its own name is no clash.
    own = client.patch(f"{LABELS}/{first['id']}", json={"name": "LAUNCH"}, headers=headers)
    assert own.status_code == 200 and own.json()["name"] == "LAUNCH"
    # Another user's names are theirs.
    assert _make(client, auth_headers(other), "launch").status_code == 201


def test_bad_name_and_colour_are_refused(client, db):
    headers = auth_headers(make_user(db))
    assert _make(client, headers, "   ").json()["code"] == post_labels.LABEL_NAME_INVALID
    assert _make(client, headers, "x" * 41).status_code == 422
    assert _make(client, headers, "ok", "#ff0000").status_code == 422
    assert client.get(LABELS, headers=headers).json()["labels"] == []


def test_fifty_labels_per_user(client, db):
    user = make_user(db)
    for i in range(MAX_LABELS_PER_USER):
        db.add(PostLabel(user_id=user.id, name=f"label {i}", color=DEFAULT_LABEL_COLOR))
    db.commit()

    refused = _make(client, auth_headers(user), "one more")

    assert refused.status_code == 409
    assert refused.json()["code"] == post_labels.LABEL_LIMIT_REACHED
    assert refused.json()["limit"] == MAX_LABELS_PER_USER
    assert db.query(PostLabel).filter(PostLabel.user_id == user.id).count() == MAX_LABELS_PER_USER


def test_attach_detach_and_the_post_read(client, db):
    user = make_user(db)
    headers = auth_headers(user)
    post = make_post(db, user)
    launch = _make(client, headers, "launch", "spot").json()
    promo = _make(client, headers, "promo").json()

    first = client.put(_post_labels(post.id, launch["id"]), headers=headers)
    assert first.status_code == 200, first.text
    again = client.put(_post_labels(post.id, launch["id"]), headers=headers)  # no-op
    client.put(_post_labels(post.id, promo["id"]), headers=headers)
    assert [lab["name"] for lab in again.json()["labels"]] == ["launch"]

    read = client.get(f"/api/posts/{post.id}", headers=headers)
    assert read.status_code == 200, read.text
    assert read.json()["labels"] == [
        {"id": launch["id"], "name": "launch", "color": "spot"},
        {"id": promo["id"], "name": "promo", "color": DEFAULT_LABEL_COLOR},
    ]
    listed = client.get("/api/posts", headers=headers).json()["posts"]
    assert [lab["name"] for lab in listed[0]["labels"]] == ["launch", "promo"]

    detached = client.delete(_post_labels(post.id, launch["id"]), headers=headers)
    assert [lab["name"] for lab in detached.json()["labels"]] == ["promo"]
    # Deleting a label takes it off its posts; the post stays.
    client.delete(f"{LABELS}/{promo['id']}", headers=headers)
    assert client.get(f"/api/posts/{post.id}", headers=headers).json()["labels"] == []
    assert db.query(PostLabelLink).count() == 0


def test_set_replaces_the_whole_set(client, db):
    user = make_user(db)
    headers = auth_headers(user)
    post = make_post(db, user)
    ids = [_make(client, headers, name).json()["id"] for name in ("a", "b", "c")]

    client.put(_post_labels(post.id), json={"label_ids": ids[:2]}, headers=headers)
    swapped = client.put(_post_labels(post.id), json={"label_ids": ids[1:]}, headers=headers)
    assert [lab["name"] for lab in swapped.json()["labels"]] == ["b", "c"]
    cleared = client.put(_post_labels(post.id), json={"label_ids": []}, headers=headers)
    assert cleared.json()["labels"] == []


def test_ten_labels_per_post(client, db):
    user = make_user(db)
    headers = auth_headers(user)
    post = make_post(db, user)
    ids = [_make(client, headers, f"l{i}").json()["id"] for i in range(MAX_LABELS_PER_POST + 1)]
    for lid in ids[:MAX_LABELS_PER_POST]:
        assert client.put(_post_labels(post.id, lid), headers=headers).status_code == 200

    refused = client.put(_post_labels(post.id, ids[-1]), headers=headers)
    assert refused.status_code == 409
    assert refused.json()["code"] == post_labels.POST_LABEL_LIMIT_REACHED
    too_many = client.put(_post_labels(post.id), json={"label_ids": ids}, headers=headers)
    assert too_many.status_code == 422  # the body's own cap
    assert db.query(PostLabelLink).filter(PostLabelLink.post_id == post.id).count() == MAX_LABELS_PER_POST


def test_another_users_label_and_post_are_not_found(client, db):
    owner, stranger = make_user(db), make_user(db)
    own_headers, their_headers = auth_headers(owner), auth_headers(stranger)
    post = make_post(db, owner)
    label = _make(client, own_headers, "launch").json()
    their_post = make_post(db, stranger)
    their_label = _make(client, their_headers, "mine").json()

    assert client.patch(f"{LABELS}/{label['id']}", json={"name": "x"}, headers=their_headers).status_code == 404
    assert client.delete(f"{LABELS}/{label['id']}", headers=their_headers).status_code == 404
    # Their label on my post, my label on their post: both 404, nothing linked.
    assert client.put(_post_labels(post.id, their_label["id"]), headers=own_headers).status_code == 404
    assert client.put(_post_labels(their_post.id, label["id"]), headers=own_headers).status_code == 404
    assert client.put(
        _post_labels(post.id), json={"label_ids": [their_label["id"]]}, headers=own_headers
    ).status_code == 404
    assert [lab["name"] for lab in client.get(LABELS, headers=their_headers).json()["labels"]] == ["mine"]
    assert db.query(PostLabelLink).count() == 0


def test_posts_list_filters_by_label(db):
    user = make_user(db)
    tagged, untagged = make_post(db, user), make_post(db, user)
    label = post_labels.create_label(db, user.id, "launch")
    post_labels.attach(db, user.id, tagged.id, label.id)

    page = list_posts(db, user, PostListFilters(label_id=label.id))

    assert [post.id for post, _ in page.rows] == [tagged.id]
    assert untagged.id not in [post.id for post, _ in page.rows]


def test_posts_list_keeps_any_selected_tag_across_pages(client, db):
    user = make_user(db)
    headers = auth_headers(user)
    tagged = [make_post(db, user), make_post(db, user)]
    make_post(db, user)
    tags = [post_labels.create_label(db, user.id, name) for name in ("one", "two")]
    for post, tag in zip(tagged, tags):
        post_labels.attach(db, user.id, post.id, tag.id)
    params = [("label_id", str(tag.id)) for tag in tags] + [("limit", "1")]
    first = client.get("/api/posts", params=params, headers=headers).json()
    assert first["has_more"]
    second = client.get("/api/posts", params=[*params, ("cursor", first["next_cursor"])], headers=headers).json()

    assert not second["has_more"]
    assert {p["id"] for p in first["posts"] + second["posts"]} == {str(post.id) for post in tagged}


def test_a_colour_outside_the_palette_is_refused_on_write_and_never_500s_a_read(client, db):
    """A label stored as ``blue`` (written around the service) made GET
    /api/post-labels 500. Every ORM write now keeps to the palette, and a read
    shows such a legacy row with the default colour."""
    import uuid

    from sqlalchemy import text

    user = make_user(db)
    headers = auth_headers(user)
    assert _make(client, headers, "sky", "blue").status_code == 422
    with pytest.raises(ValueError):
        PostLabel(user_id=user.id, name="sky", color="blue")

    db.execute(
        text("INSERT INTO post_labels (id, user_id, name, color) VALUES (:id, :user, 'legacy', 'blue')"),
        {"id": uuid.uuid4(), "user": user.id},
    )
    db.commit()
    listed = client.get(LABELS, headers=headers)
    assert listed.status_code == 200, listed.text
    assert [(lab["name"], lab["color"]) for lab in listed.json()["labels"]] == [("legacy", DEFAULT_LABEL_COLOR)]
