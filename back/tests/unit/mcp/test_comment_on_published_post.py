"""``comment_on_published_post`` and ``POST /api/v1/posts/{id}/comment-on-network``: one
operation over the web's writer (``services/publish/live_comment``; how the comment is sent is
``tests/integration/tasks/test_added_comment.py``), and ``cancel_scheduled`` stops one that waits."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import httpx
import pytest
from fastmcp.exceptions import ToolError

from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.services import api_keys
from app.services.publish import added_comment
from tests.factories import make_connection, make_post, make_publish_task, make_scheduled_post, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db
TEXT = "https://example.com/repo"
SENT = {"platform_post_id": "p1", "platform_post_ids": ["p1"], "published_part_count": 1,
        "resolved_parts": [{"text": "Hello", "media_ids": []}]}


@pytest.fixture()
def sent(db, fake_redis):  # noqa: F811
    """One post out on X (published now), Threads (scheduled) and LinkedIn, which takes no comment."""
    user = make_user(db, is_admin=True)  # no channel limit in the way
    x, threads, linkedin = make_x_connection(db, user), *(
        make_connection(db, user, platform=p) for p in ("threads", "linkedin"))
    post = make_post(db, user, content="Hello", status="archived", social_connection_id=x.id)
    now = datetime.now(timezone.utc)
    direct = make_publish_task(db, user, post=post, connection=x, status="success", platform="x", completed_at=now, **SENT)
    queued = make_scheduled_post(db, user, post, threads, status="published", published_at=now, **SENT)
    make_scheduled_post(db, user, post, linkedin, status="published", published_at=now, **SENT)
    db.commit()
    return user, post, direct, queued


def _parts(db, row):
    db.expire_all()
    return [p["text"] for p in db.get(type(row), row.id).resolved_parts]


async def test_it_is_queued_on_every_account_that_takes_one_and_cancel_stops_each(db, monkeypatch, sent):
    from app.mcp.tools_publish import cancel_scheduled
    from app.mcp.tools_published import comment_on_published_post

    user, post, direct, queued = sent
    as_caller(monkeypatch, db, user)
    out = await comment_on_published_post(post_id=str(post.id), text=TEXT, delay_seconds=1800)
    assert out["status"] == "queued" and str(post.id) in out["post_url"]
    assert {a["delivery_id"] for a in out["added"]} == {str(direct.id), str(queued.id)}
    assert [(s["network"], bool(s["reason"])) for s in out["skipped"]] == [("linkedin", True)]
    for row in (direct, queued):
        assert _parts(db, row) == ["Hello", TEXT]
        # Checked again before it goes: the app that added it.
        assert db.get(type(row), row.id).confirmed_settings[added_comment.KEY]["grant_id"]
        done = await cancel_scheduled(scheduled_post_id=str(row.id))
        assert (done["status"], done["post_status"]) == ("success" if row is direct else "published", "archived")
        assert _parts(db, row) == ["Hello"]
    assert db.get(PublishTask, direct.id).status == "success"
    assert db.get(ScheduledPost, queued.id).status == "published"
    with pytest.raises(ToolError):  # a delivery that is over is no waiting one
        await cancel_scheduled(scheduled_post_id=str(direct.id))


async def test_a_refusal_names_each_delivery_and_a_strange_id_is_not_found(db, monkeypatch, sent):
    from app.mcp.tools_published import comment_on_published_post

    user, post, direct, _ = sent
    as_caller(monkeypatch, db, user)
    draft = make_post(db, user, content="d")
    db.commit()
    for args, code in (
        ({"post_id": str(draft.id)}, "comment_not_possible"),
        ({"post_id": str(post.id), "delivery_ids": [str(draft.id)]}, "not_found"),
        ({"post_id": str(direct.id)}, "not_found"),
        ({"post_id": str(post.id), "delay_seconds": 5}, "invalid_argument"),
    ):
        with pytest.raises(ToolError) as refused:
            await comment_on_published_post(text=TEXT, **args)
        assert json.loads(str(refused.value))["code"] == code
    assert _parts(db, direct) == ["Hello"]


async def test_the_api_queues_it_on_the_named_delivery(db, sent):
    from app.main import app
    from app.mcp.registry import SCOPE_DRAFTS, SCOPE_PUBLISH, SCOPE_READ

    user, post, direct, queued = sent
    _row, secret = api_keys.create_key(db, user, name="ci", scopes=[SCOPE_READ, SCOPE_DRAFTS, SCOPE_PUBLISH])
    db.commit()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        answer = await client.post(f"/api/v1/posts/{post.id}/comment-on-network",
                                   headers={"Authorization": f"Bearer {secret}"},
                                   json={"text": TEXT, "delivery_ids": [str(direct.id)]})
    assert answer.status_code == 200, answer.text
    assert [a["delivery_id"] for a in answer.json()["added"]] == [str(direct.id)] and answer.json()["skipped"] == []
    assert _parts(db, direct) == ["Hello", TEXT] and _parts(db, queued) == ["Hello"]
