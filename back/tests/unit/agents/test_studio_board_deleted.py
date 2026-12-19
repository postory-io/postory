"""A Studio card that went out and was then deleted from its platform by Postory
("Delete from X") reads ``deleted`` on the board: it said "Published"."""

from __future__ import annotations

import pytest

from app.models.platform_deletion import PlatformDeletion
from tests.factories import make_post, make_publish_task, make_user, make_x_connection

pytestmark = pytest.mark.db


def test_a_published_card_deleted_from_its_platform_reads_deleted(db):
    from app.services.sessions.board_view import read_board

    user = make_user(db)
    connection = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    shadow = make_post(db, user, social_connection_id=connection.id, status="session_shadow")
    task = make_publish_task(db, user, post=shadow, connection=connection, status="success", published_part_count=1)
    db.commit()
    state = {"_user_id": str(user.id), "posts": [{"id": "s", "db_post_id": str(shadow.id)}]}

    placement = read_board(state)["placements"]["s"]
    assert placement["state"] == "published" and "deleted" not in placement

    db.add(PlatformDeletion(user_id=user.id, social_connection_id=connection.id, platform="x",
                            post_id=shadow.id, delivery_kind="direct", delivery_id=task.id,
                            platform_post_id="1", part_index=0, status="deleted"))
    db.commit()

    placement = read_board(state)["placements"]["s"]
    assert placement["state"] == "published" and placement["deleted"] is True


def test_a_placing_refused_for_an_account_to_reconnect_carries_the_way_there():
    """"reconnect on the Channels page" with no link. The card says so as a field, any op."""
    from app.agents.graph.schedule_finalize import build_cards

    publish = {"ok": False, "op": "publish_now", "code": "preflight_failed", "issues": ["reauth_required"],
               "post_id": "p1", "connection_ids": ["c1"]}
    schedule = {"ok": False, "op": "schedule_next_slot", "code": "token_expired", "post_id": "p1",
                "connection_ids": ["c1"]}
    other = {"ok": False, "op": "publish_now", "code": "draft_changed", "post_id": "p1", "connection_ids": ["c1"]}

    cards = build_cards({}, [publish, schedule, other])

    assert [(c["action"], c.get("reconnect", False)) for c in cards] == [
        ("publish_now", True), ("schedule_next_slot", True), ("publish_now", False)]


def test_an_old_card_saved_from_its_button_keeps_the_account_it_shows(db, monkeypatch):
    """A card written for Bluesky before posts kept their account, saved as a draft
    after Write for moved to X, was saved for X. Its button names the Bluesky account."""
    from app.agents.graph.pipeline.schedule_ops import run_plan
    from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
    from app.models.post import Post
    from tests.factories import make_bluesky_connection, make_credit_purchase

    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    x = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    sky = make_bluesky_connection(db, user)
    db.commit()
    card = {"id": "p1", "post": "Old post", "content_platform": "bluesky", "updated_at": "2026-11-22T08:00:00+00:00"}
    state = {"_turn_message": "Save as draft", "_timezone": "UTC", "_user_id": str(user.id),
             "social_connection_id": str(x.id), "social_connection_ids": [str(x.id)], "posts": [card],
             "_turn_button_connection_ids": [str(sky.id)]}
    plan = SchedulePlan.model_validate({"operations": [
        {"action": "save_draft", "list": "board", "post_id": "p1", "connection_ids": [str(sky.id)]}]})

    results, saved = run_plan(str(user.id), state, plan)

    assert [r["code"] for r in results] == ["draft_saved"], results
    assert results[0]["connection_ids"] == [str(sky.id)]
    assert str(db.get(Post, saved["p1"]).social_connection_id) == str(sky.id)


def test_a_publish_status_read_says_a_copy_deleted_from_its_platform(db, monkeypatch):
    """The chat's "Published · X View" opened a post Postory had deleted from X."""
    from app.services.publish import views

    monkeypatch.setattr(views, "get_user_publish_tasks", lambda _uid: set())
    monkeypatch.setattr(views, "get_publish_result", lambda _tid: None)
    user = make_user(db)
    connection = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    post = make_post(db, user, social_connection_id=connection.id, status="archived")
    task = make_publish_task(db, user, post=post, connection=connection, status="success", celery_task_id="c1",
                             platform_post_url="https://x.com/me/status/1")
    db.commit()

    (status,) = views.tasks_status(db, user, task_ids="c1").tasks
    assert (status.status, status.permalink, status.platform_deleted) == ("completed", "https://x.com/me/status/1", False)

    db.add(PlatformDeletion(user_id=user.id, social_connection_id=connection.id, platform="x", post_id=post.id,
                            delivery_kind="direct", delivery_id=task.id, platform_post_id="1", part_index=0,
                            status="deleted"))
    db.commit()
    (status,) = views.tasks_status(db, user, task_ids="c1").tasks
    assert (status.permalink, status.platform_deleted) == (None, True)
