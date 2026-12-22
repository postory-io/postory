"""The publishing tools on Threads and Bluesky accounts.

What the other suites do not already pin: the Threads media rules the shared
preflight gained (the web gains them too), the audit row's ``platform`` stamp
the goal's readers count from, the Threads topic tag frozen with an approved
delivery, the delivery boundary admitting a Threads or Bluesky row, and the X-only
products answering a Threads account with a fact.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.mcp import identity
from app.models.mcp_oauth import McpAuditEvent
from app.services.publish_media_preflight import (
    THREADS_MAX_IMAGE_BYTES,
    THREADS_MAX_VIDEO_BYTES,
    collect_threads_media_issues,
)
from tests.factories import (
    make_connection,
    make_credit_purchase,
    make_post,
    make_publish_task,
    make_threads_connection,
    make_user,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._publish_support import solo  # noqa: F401  (fixture import)

PUBLISH = ("x", "threads", "bluesky")


def _item(media_type="image", mime="image/jpeg", size=1024):
    return SimpleNamespace(media_type=media_type, mime_type=mime, file_size=size)


def _codes(items) -> list[str]:
    return [issue.code for issue in collect_threads_media_issues(items)]


def test_threads_media_rules_match_what_the_publisher_sends():
    """1 item = an image or video post, 2-20 a carousel (``threads_publish``)."""
    assert _codes([_item()]) == []
    assert _codes([_item() for _ in range(20)]) == []
    assert _codes([_item() for _ in range(21)]) == ["too_many_media"]
    assert _codes([_item(mime="image/webp")]) == ["unsupported_image_type"]
    assert _codes([_item(size=THREADS_MAX_IMAGE_BYTES + 1)]) == ["image_too_large"]
    assert _codes([_item("video", "video/mp4", THREADS_MAX_VIDEO_BYTES)]) == []
    assert _codes([_item("video", "video/mp4", THREADS_MAX_VIDEO_BYTES + 1)]) == [
        "video_too_large"
    ]


def test_acting_as_names_the_platform_of_the_account():
    identity.begin("create_draft")
    identity.noted(SimpleNamespace(platform="threads", platform_username="th"))
    assert identity.block() == {"acting_as": {"threads": "th", "label": "@th · Threads"}}
    assert identity.platform() == "threads"
    assert identity.current_tool() == "create_draft"

    identity.begin()
    identity.noted(SimpleNamespace(platform="x", platform_username="me"))
    assert identity.block() == {"acting_as": {"x": "me", "label": "@me · X"}}

    # Two accounts in one answer: the key is dropped, never a wrong one.
    identity.noted(SimpleNamespace(platform="bluesky", platform_username="me"))
    assert identity.block() == {} and identity.platform() is None


@pytest.fixture()
def threads_user(db, monkeypatch):
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    threads = make_threads_connection(db, user, platform_username="th")
    as_caller(monkeypatch, db, user)
    return user, threads


@pytest.mark.db
async def test_a_call_on_a_threads_account_stamps_its_platform_on_the_audit_row(
    db, fake_redis, threads_user
):
    from app.mcp.tools_drafts import create_draft

    _user, threads = threads_user
    await create_draft(parts=[{"text": "hi"}])

    db.expire_all()
    event = db.query(McpAuditEvent).filter(McpAuditEvent.tool == "create_draft").one()
    assert event.status == "ok"
    assert event.args_summary["platform"] == "threads"


@pytest.mark.db
async def test_the_threads_topic_is_frozen_with_the_approved_delivery(
    db, fake_redis, threads_user
):
    from app.mcp.tools_drafts import create_draft, update_draft
    from app.models.post import Post
    from app.services.publish.preflight import preflight
    from app.tasks.publisher.options import direct_options

    user, threads = threads_user
    draft = (await create_draft(parts=[{"text": "hi"}], topic_tag="Postory"))["draft"]
    row = db.get(Post, uuid.UUID(draft["id"]))
    tagged = preflight(db, user, row, threads, allowed_platforms=PUBLISH)
    assert tagged.ok, tagged.issues
    assert tagged.confirmed_settings["topic_tag"] == "Postory"

    # An approval is bound to the topic: clearing it changes the fingerprint.
    await update_draft(post_id=draft["id"], topic_tag="")
    db.expire_all()
    row = db.get(Post, uuid.UUID(draft["id"]))
    cleared = preflight(db, user, row, threads, allowed_platforms=PUBLISH)
    assert "topic_tag" not in cleared.confirmed_settings
    assert cleared.fingerprint != tagged.fingerprint

    # The worker sends the frozen topic, not the composer's argument.
    task = SimpleNamespace(
        created_via="mcp", mcp_grant_id=None, confirmed_settings=tagged.confirmed_settings
    )
    options, _text = direct_options(
        row, task, connection_id=str(threads.id), platform="threads", text="hi",
        topic_tag=None, community_id=None, share_with_followers=True, is_ghost=False,
    )
    assert options.topic_tag == "Postory"


@pytest.mark.db
@pytest.mark.parametrize(("platform", "allowed"), [("threads", True), ("bluesky", True),
                                                   ("linkedin", True), ("instagram", True),
                                                   ("tiktok", True), ("google_business", False)])  # TikTok public since 2026-12-22
def test_the_delivery_boundary_admits_threads_and_bluesky(db, solo, platform, allowed):
    """``mcp_authorization`` checked ``platform == "x"``: every approved Threads
    or Bluesky delivery would have been refused at the worker."""
    from app.services.publish.mcp_authorization import mcp_delivery_allowed
    from app.services.publish_credits import publish_cost

    user, _x, grant = solo
    conn = make_connection(db, user, platform=platform, platform_user_id=f"{platform}-1")
    post = make_post(db, user, content="Approved", social_connection_id=conn.id)
    row = make_publish_task(
        db, user, post=post, connection=conn, platform=platform, created_via="mcp",
        mcp_grant_id=grant, mcp_grant_token_version=user.token_version or 0,
        confirmed_settings={"community_id": None, "share_with_followers": True,
                            "credits_per_delivery": publish_cost(user)},
        resolved_parts=[{"text": "Approved", "media_ids": []}],
    )
    db.commit()
    assert mcp_delivery_allowed(db, row) is allowed
