"""A record written down on one side and put into the other is the same record."""

import copy
import uuid

import pytest
from fastapi import HTTPException

from app.models.media_asset import MediaAsset
from app.models.post import Post
from app.models.post_label import PostLabelLink
from app.models.post_media import PostMedia
from app.services import post_labels
from app.services.sync import documents, writing
from tests.factories import make_connection, make_post, make_post_media, make_thread_post, make_user


def _asset(db, user):
    row = MediaAsset(
        id=uuid.uuid4(), user_id=user.id, r2_key=f"{user.id}/library/{uuid.uuid4()}.jpg", public_url="https://x/a.jpg",
        media_type="image", mime_type="image/jpeg", file_size=10, file_name="a.jpg", status="uploaded",
        source="upload", keep_in_library=True,
    )
    db.add(row)
    db.flush()
    return row


def _doc(db, user, post_id):
    db.expire_all()
    return documents.load(db, user.id, "post", [post_id])[post_id]


@pytest.fixture()
def two(db):
    """A thread with files, a label and an account's own version; and the other side's user."""
    here, there = make_user(db), make_user(db)
    x, li = make_connection(db, here, platform="x"), make_connection(db, here, platform="threads")
    post = make_thread_post(
        db, here, parts=["one", "two", "three"], social_connection_id=x.id, first_comment="hi",
        per_connection_settings={str(li.id): {"target": True, "parts_override": ["a", "b"], "reply_control": "everyone"}},
    )
    for segment in (None, post.segments[0].id):
        asset = _asset(db, here)
        make_post_media(db, post, segment_id=segment, asset_id=asset.id, r2_key=asset.r2_key, alt_text="alt")
    label = post_labels.create_label(db, here.id, "Launch")
    post_labels.set_labels(db, here.id, post.id, [label.id])
    return here, there, post, x, li, label


def _translate(db, doc, here, there):
    """What a copy does with ids before it writes, for the test: a fresh twin of everything named."""
    text = __import__("json").dumps(doc["content"])
    ids = {}
    for key in documents.accounts_of(doc):
        c = db.get(__import__("app.models.social_connection", fromlist=["x"]).SocialConnection, uuid.UUID(key))
        ids[key] = str(make_connection(db, there, platform=c.platform).id)
    for key in documents.files_of(doc["content"]):
        ids[key] = str(_asset(db, there).id)
    for key in doc["content"]["labels"]:
        ids[key] = str(post_labels.create_label(db, there.id, "Launch").id)
    # On another server the parts and files keep their ids; in one database they need new ones.
    for part in doc["content"]["parts"]:
        for key in [part["id"], *(f["id"] for f in part["files"])]:
            if key:
                ids[key] = str(uuid.uuid4())
    for old, new in ids.items():
        text = text.replace(old, new)
    return __import__("json").loads(text), ids


@pytest.mark.parametrize("check", [True, False])
def test_a_post_arrives_whole(db, two, check):
    here, there, post, *_ = two
    doc = _doc(db, here, post.id)
    assert doc["whole"] and len(doc["content"]["parts"]) == 3
    content, _ = _translate(db, doc, here, there)
    new_id = uuid.uuid4()
    writing.write_post(db, there, new_id, content, check=check)
    back = _doc(db, there, new_id)
    assert back["content"] == content
    assert back["rev"] == documents.rev(content)
    # Written again, nothing moves.
    writing.write_post(db, there, new_id, content, check=check, base_rev=back["rev"])
    assert _doc(db, there, new_id)["rev"] == back["rev"]


def test_an_edit_moves_removes_and_adds(db, two):
    here, there, post, *_ = two
    content, _ = _translate(db, _doc(db, here, post.id), here, there)
    new_id = uuid.uuid4()
    writing.write_post(db, there, new_id, content, check=True)
    edited = copy.deepcopy(content)
    file = edited["parts"][1]["files"].pop()
    edited["parts"] = [edited["parts"][0], edited["parts"][2], {"id": str(uuid.uuid4()), "text": "new", "delay": 60, "files": [file]}]
    edited["parts"][0]["files"] = []
    edited["labels"] = []
    edited["settings"] = {}
    edited["plug"] = {"likes": 5, "window": 60, "reply": "thanks", "repost": False}
    writing.write_post(db, there, new_id, edited, check=True)
    assert _doc(db, there, new_id)["content"] == edited
    assert db.query(PostMedia).filter_by(post_id=new_id).count() == 1
    assert db.query(PostLabelLink).filter_by(post_id=new_id).count() == 0


def test_an_account_the_other_side_does_not_see_keeps_its_settings(db, two):
    here, _there, post, x, li, _label = two
    content = copy.deepcopy(_doc(db, here, post.id)["content"])
    content["account"], content["settings"] = None, {}
    content["parts"][0]["text"] = "edited there"
    writing.write_post(db, here, post.id, content, unseen=[x.id, li.id], check=True)
    now = _doc(db, here, post.id)["content"]
    assert now["account"] == str(x.id) and now["settings"][str(li.id)]["parts_override"] == ["a", "b"]
    assert now["parts"][0]["text"] == "edited there"


def test_a_copy_that_read_an_older_post_writes_nothing(db, two):
    here, _there, post, *_ = two
    doc = _doc(db, here, post.id)
    content = copy.deepcopy(doc["content"])
    content["parts"][0]["text"] = "mine"
    with pytest.raises(writing.Stale):
        writing.write_post(db, here, post.id, content, base_rev="0" * 40, check=True)
    db.rollback()
    assert _doc(db, here, post.id)["rev"] == doc["rev"]


def test_nobody_writes_over_another_users_records(db):
    mine, other = make_user(db), make_user(db)
    theirs = make_thread_post(db, other, parts=["a", "b"])
    file = make_post_media(db, theirs, asset_id=_asset(db, other).id)
    db.flush()
    foreign_account, foreign_asset = make_connection(db, other, platform="x"), _asset(db, other)
    foreign_label = post_labels.create_label(db, other.id, "Theirs")
    empty = documents.load(db, mine.id, "post", [make_post(db, mine).id])
    content = copy.deepcopy(next(iter(empty.values()))["content"])

    def refused(post_id, **change):
        with pytest.raises(HTTPException) as caught:
            with db.begin_nested():
                writing.write_post(db, mine, post_id, {**copy.deepcopy(content), **change}, check=True)
        return caught.value.code

    segment = str(theirs.segments[0].id)
    part = {"id": None, "text": "x", "delay": None, "files": []}
    assert refused(theirs.id) == writing.ID_TAKEN
    assert refused(uuid.uuid4(), parts=[part, {**part, "id": segment}]) == writing.ID_TAKEN
    assert refused(uuid.uuid4(), parts=[{**part, "files": [{"id": str(file.id), "asset": None, "alt": None}]}]) == writing.ID_TAKEN
    assert refused(uuid.uuid4(), parts=[
        {**part, "files": [{"id": str(uuid.uuid4()), "asset": str(foreign_asset.id), "alt": None}]}]) == writing.FILE_MISSING
    new_id = uuid.uuid4()
    writing.write_post(db, mine, new_id, {
        **copy.deepcopy(content), "account": str(foreign_account.id), "labels": [str(foreign_label.id)],
        "settings": {str(foreign_account.id): {"target": True}},
    }, check=True)
    now = _doc(db, mine, new_id)["content"]
    assert now["account"] is None and now["settings"] == {} and now["labels"] == []
    writing.delete(db, mine, "post", theirs.id)
    assert db.get(Post, theirs.id) is not None


def test_archived_by_hand_travels_both_ways(db):
    user = make_user(db)
    post = make_post(db, user)
    content = _doc(db, user, post.id)["content"]
    writing.write_post(db, user, post.id, {**content, "archived": True}, check=True)
    assert db.get(Post, post.id).status == "archived"
    writing.write_post(db, user, post.id, {**content, "archived": False}, check=True)
    assert db.get(Post, post.id).status == "draft"


def test_small_records_meet_by_name(db):
    user = make_user(db)
    label = post_labels.create_label(db, user.id, "Launch")
    assert writing.write_label(db, user, None, {"name": "launch", "color": label.color}) == label.id
    folder = writing.write_folder(db, user, None, {"name": "Photos", "parent": None})
    assert writing.write_folder(db, user, None, {"name": "photos", "parent": None}) == folder
    skill = {"name": "Hooks", "slug": "hooks-x", "description": "", "instructions": "do", "kind": "general",
             "auto_apply": True, "always": False, "enabled": True, "cover": None, "default": False}
    made = writing.write_skill(db, user, None, skill)
    assert writing.write_skill(db, user, None, {**skill, "name": "Hooks 2"}) == made
    asset = _asset(db, user)
    writing.write_media(db, user, asset.id, {"name": "b.jpg", "alt": "x", "folder": str(folder), "keep": True})
    assert (asset.file_name, asset.alt_text, asset.folder_id) == ("b.jpg", "x", folder)
    for kind, row_id in (("label", label.id), ("folder", folder), ("skill", made)):
        writing.delete(db, user, kind, row_id)
        writing.delete(db, user, kind, row_id)
        assert documents.load(db, user.id, kind, [row_id]) == {}


def test_an_approved_copy_travels_without_its_price_or_upload_session():
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from app.services.publish.async_delivery import state_key

    settings = {"title": "Hi", "credits_per_delivery": 3, state_key("youtube"): {"session_uri": "https://up"}}
    row = SimpleNamespace(parts_confirmed_at=datetime.now(timezone.utc), resolved_parts=[["Hi", []]],
                          confirmed_settings=settings)
    assert documents._confirmed(row)["settings"] == {"title": "Hi"}
