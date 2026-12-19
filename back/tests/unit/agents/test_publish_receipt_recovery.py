"""A historical Publish now receipt follows its current target deliveries after retry."""
from datetime import datetime, timedelta, timezone

import pytest

from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
from app.models.publish_task import PublishTask
from app.schemas.session import ActionCard, ChatMessage
from app.services.sessions.board_view import apply_board, read_board
from tests.factories import make_post, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401


@pytest.mark.db
def test_history_follows_rearmed_task_off_board_without_changing_completed_sibling(db, fake_redis):  # noqa: F811
    user = make_user(db)
    x = make_x_connection(db, user)
    sky = make_x_connection(db, user, platform_user_id="sky", platform_username="sky")
    post = make_post(db, user, social_connection_id=x.id)
    old = PublishTask(user_id=user.id, post_id=post.id, social_connection_id=x.id, platform="x",
                      celery_task_id="legacy", status="failed", attempt_started_at=None)
    retry = PublishTask(user_id=user.id, post_id=post.id, social_connection_id=x.id, platform="x",
                        celery_task_id="old-celery", status="failed", published_part_count=1,
                        attempt_started_at=datetime.now(timezone.utc))
    success = PublishTask(user_id=user.id, post_id=post.id, social_connection_id=sky.id, platform="bluesky",
                          celery_task_id="sky-done", status="success")
    db.add_all([old, retry, success])
    db.commit()
    card = ActionCard(kind="publish_status", action="publish_now", post_id=str(post.id),
                      connection_ids=[str(x.id), str(sky.id)], task_ids=["old-celery", "sky-done"])
    state = {"_user_id": str(user.id), "posts": [], ACTION_CARDS_LOG_KEY: [{"cards": [card.model_dump(mode="json")]}]}
    message = ChatMessage(type="agent", timestamp=datetime.now(timezone.utc), content="", cards=[card])
    for status in ("pending", "success", "failed"):
        retry.celery_task_id = "new-celery"
        retry.status = status
        retry.attempt_started_at = datetime.now(timezone.utc) + timedelta(seconds=1)
        db.commit()
        _, messages = apply_board([], [message], read_board(state))
        assert messages[0].cards[0].task_ids == ["new-celery", "sky-done"]
        assert card.task_ids == ["old-celery", "sky-done"]  # persisted history is unchanged
        assert retry.published_part_count == 1
    foreign = make_user(db)
    _, messages = apply_board([], [message], read_board({**state, "_user_id": str(foreign.id)}))
    assert messages[0].cards[0].task_ids == card.task_ids


def test_scheduled_receipts_keep_their_exact_rows_and_unrelated_targets_are_not_used():
    card = ActionCard(kind="publish_status", post_id="p", connection_ids=["x"],
                      task_ids=[], scheduled_post_ids=["row"])
    board = {"publish_tasks": {"p": {"x": "new", "other": "unrelated"}}}
    _, messages = apply_board([], [ChatMessage(type="agent", timestamp=datetime.now(timezone.utc), content="", cards=[card])], board)
    assert messages[0].cards[0].scheduled_post_ids == ["row"]
    assert messages[0].cards[0].task_ids == []
    direct = card.model_copy(update={"scheduled_post_ids": [], "task_ids": ["old"]})
    _, messages = apply_board([], [ChatMessage(type="agent", timestamp=datetime.now(timezone.utc), content="", cards=[direct])], board)
    assert messages[0].cards[0].task_ids == ["new"]
