"""Post labels over MCP: ``labels`` on ``create_draft`` and
``update_draft`` (by name; a new name makes a label), ``tag`` on
``list_drafts`` and ``list_scheduled``, and ``labels`` on their items."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from fastmcp.exceptions import ToolError

from app.models.post_label import DEFAULT_LABEL_COLOR, PostLabel
from app.services import post_labels
from tests.factories import make_post, make_scheduled_post, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._publish_support import solo  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

_BASE = datetime.now(timezone.utc) + timedelta(days=3)


@pytest.fixture()
def one(db, monkeypatch):
    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1", platform_username="me_x")
    as_caller(monkeypatch, db, user)
    return user


def _names(db, post_id) -> list[str]:
    db.expire_all()
    pid = UUID(str(post_id))
    return [lab.name for lab in post_labels.labels_of(db, [pid])[pid]]


async def test_create_draft_with_labels_makes_the_missing_ones(db, fake_redis, one):
    from app.mcp.tools_drafts import create_draft, get_draft

    post_labels.create_label(db, one.id, "Launch", "spot")

    body = await create_draft(parts=[{"text": "Hello"}], labels=["launch", "Promo", "promo"])

    post_id = body["draft"]["id"]
    assert sorted(body["draft"]["labels"]) == ["Launch", "Promo"]
    assert sorted(_names(db, post_id)) == ["Launch", "Promo"]
    made = db.query(PostLabel).filter(PostLabel.name == "Promo").one()
    assert made.color == DEFAULT_LABEL_COLOR
    # The existing label kept its colour, and no duplicate was made.
    assert db.query(PostLabel).filter(PostLabel.user_id == one.id).count() == 2
    assert sorted((await get_draft(post_id=post_id))["draft"]["labels"]) == ["Launch", "Promo"]


async def test_create_draft_with_too_many_labels_writes_nothing(db, fake_redis, one):
    from app.mcp.tools_drafts import create_draft
    from app.models.post import Post

    with pytest.raises(ToolError):
        await create_draft(parts=[{"text": "Hello"}], labels=[f"l{i}" for i in range(11)])

    db.expire_all()
    assert db.query(Post).filter(Post.user_id == one.id).count() == 0
    assert db.query(PostLabel).count() == 0


async def test_update_draft_replaces_labels(db, fake_redis, one):
    from app.mcp.tools_drafts import create_draft, update_draft

    post_id = (await create_draft(parts=[{"text": "Hello"}], labels=["a", "b"]))["draft"]["id"]

    swapped = await update_draft(post_id=post_id, labels=["b", "c"])
    assert sorted(swapped["draft"]["labels"]) == ["b", "c"]
    assert sorted(_names(db, post_id)) == ["b", "c"]

    cleared = await update_draft(post_id=post_id, labels=[])
    assert "labels" not in cleared["draft"]
    assert _names(db, post_id) == []


async def test_list_drafts_filters_by_tag(db, fake_redis, one):
    from app.mcp.tools_drafts import list_drafts

    tagged = make_post(db, one, content="tagged")
    make_post(db, one, content="untagged")
    label = post_labels.create_label(db, one.id, "Launch")
    post_labels.attach(db, one.id, tagged.id, label.id)

    page = await list_drafts(tag="LAUNCH")
    assert [item["id"] for item in page["items"]] == [str(tagged.id)]
    assert page["items"][0]["labels"] == ["Launch"]

    everything = await list_drafts()
    assert len(everything["items"]) == 2
    assert [i.get("labels") for i in everything["items"] if i["id"] != str(tagged.id)] == [None]
    # A name the user has no label for matches nothing (never the whole list).
    assert (await list_drafts(tag="nope"))["items"] == []


async def test_list_scheduled_filters_by_tag(db, fake_redis, solo):
    from app.mcp.tools_publish import list_scheduled

    user, connection, _grant = solo
    tagged = make_post(db, user, content="tagged", status="scheduled")
    other = make_post(db, user, content="other", status="scheduled")
    make_scheduled_post(db, user, post=tagged, connection=connection, scheduled_at=_BASE)
    make_scheduled_post(
        db, user, post=other, connection=connection, scheduled_at=_BASE + timedelta(hours=1)
    )
    db.commit()
    label = post_labels.create_label(db, user.id, "launch")
    post_labels.attach(db, user.id, tagged.id, label.id)

    page = await list_scheduled(tag="Launch")
    assert [item["post_id"] for item in page["items"]] == [str(tagged.id)]
    assert page["items"][0]["labels"] == ["launch"]

    both = (await list_scheduled())["items"]
    assert [item["post_id"] for item in both] == [str(tagged.id), str(other.id)]
    assert "labels" not in both[1]
    assert (await list_scheduled(tag="nope"))["items"] == []


async def test_list_scheduled_cursor_is_bound_to_its_tag(db, fake_redis, solo):
    from app.mcp.tools_publish import list_scheduled

    user, connection, _grant = solo
    for hour in range(3):
        post = make_post(db, user, content=f"p{hour}", status="scheduled")
        make_scheduled_post(
            db, user, post=post, connection=connection, scheduled_at=_BASE + timedelta(hours=hour)
        )
    db.commit()

    cursor = (await list_scheduled(limit=1))["next_cursor"]
    assert cursor
    with pytest.raises(ToolError):
        await list_scheduled(limit=1, cursor=cursor, tag="launch")
