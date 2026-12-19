"""A board post archived from the chat (the offer's click, no publish queued) is restored by words.

The card went to the chat's archive alone — its saved draft, if any, still a draft — so SCHEDULE's search never
found it as archived. SCHEDULE's list now carries such cards (``schedule_more_ops.chat_archive_items``) and its
restore brings one back by the History panel's Restore (``sessions.post_archive.restore_card_to_board``).
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from tests.factories import make_post, make_scheduled_post, make_x_connection
from tests.factories.adk_sessions import make_session_post
from tests.factories.credits import make_credit_purchase
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)


def _archive(state, card):
    from app.agents.tools.post_core import archive_posts_core

    assert archive_posts_core(state, [card["id"]])["success"] is True


@pytest.mark.integration
def test_an_archived_card_with_no_draft_is_listed_and_restored_by_words(db, user, fake_redis):
    from app.agents.graph.pipeline.schedule_more_ops import CHAT_ARCHIVED, chat_archive_items
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY, _Run
    from app.agents.graph.pipeline.schedule_schemas import ScheduleOp

    x = make_x_connection(db, user)
    a = make_session_post(post="Prune roses in late winter", social_connection_id=str(x.id))
    b = make_session_post(post="Tea brewing basics", social_connection_id=str(x.id))
    state = {"posts": [a, b], "archived_posts": [], "_user_id": str(user.id)}
    _archive(state, a)

    [item] = chat_archive_items(db, user, state)
    assert item["post_id"] == a["id"] and item[CHAT_ARCHIVED] and item["kind"] == "archived"
    assert item["preview"].startswith("Prune roses")

    state[SCHEDULE_LIST_KEY] = [item]
    run = _Run(db, user, state)
    run.run(ScheduleOp(action="restore", list="calendar", position=1))

    [result] = run.results
    assert (result["code"], result["ok"], result["session_post_id"]) == ("restored", True, a["id"])
    assert result["params"]["unsaved"] is True and result["params"]["preview"].startswith("Prune roses")
    assert [p["id"] for p in state["posts"]] == [a["id"], b["id"]]  # back in its place
    assert state["archived_posts"] == [] and state["selected_post_id"] == a["id"]
    assert chat_archive_items(db, user, state) == []


@pytest.mark.integration
def test_an_archived_card_with_a_saved_draft_comes_back_on_that_draft(db, user, fake_redis):
    from app.agents.graph.pipeline.schedule_more_ops import chat_archive_items
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY, _Run
    from app.agents.graph.pipeline.schedule_schemas import ScheduleOp
    from app.models.post import Post

    x = make_x_connection(db, user)
    draft = make_post(db, user, content="Prune roses", status="draft", social_connection_id=x.id)
    db.commit()
    card = make_session_post(post="Prune roses", social_connection_id=str(x.id), saved_draft_id=str(draft.id))
    state = {"posts": [card], "archived_posts": [], "_user_id": str(user.id)}
    _archive(state, card)
    before = db.query(Post).filter(Post.user_id == user.id).count()

    state[SCHEDULE_LIST_KEY] = chat_archive_items(db, user, state)
    run = _Run(db, user, state)
    run.run(ScheduleOp(action="restore", list="calendar", post_id=card["id"]))

    [result] = run.results
    assert (result["code"], result["post_id"], result["params"]["unsaved"]) == ("restored", str(draft.id), False)
    [back] = state["posts"]
    assert back["saved_draft_id"] == str(draft.id)
    db.expire_all()
    assert db.query(Post).filter(Post.user_id == user.id).count() == before  # no second draft
    assert db.get(Post, draft.id).status == "draft"


@pytest.mark.integration
def test_a_card_whose_draft_is_archived_is_left_to_the_calendar_search(db, user, fake_redis):
    """A queued card's archive archived its draft: the search finds that post, the chat card never twice."""
    from app.agents.graph.pipeline.manage_archive import archive_with_deliveries
    from app.agents.graph.pipeline.schedule_more_ops import chat_archive_items

    x = make_x_connection(db, user)
    make_credit_purchase(db, user, credits=50)
    draft = make_post(db, user, content="hello", status="scheduled", social_connection_id=x.id)
    make_scheduled_post(db, user, draft, x, status="pending", scheduled_at=datetime.now(timezone.utc) + timedelta(days=1))
    db.commit()
    card = make_session_post(post="hello", social_connection_id=str(x.id), saved_draft_id=str(draft.id))
    snapshot = {"id": "v1", "post": "old", "original_post_id": "other", "archived_at": "2026-11-01T00:00:00+00:00"}
    state = {"posts": [card], "archived_posts": [snapshot], "_user_id": str(user.id)}
    assert asyncio.run(archive_with_deliveries(state, card["id"]))["success"] is True

    assert chat_archive_items(db, user, state) == []  # neither the archived draft's card nor a history snapshot
