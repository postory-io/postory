"""A new post scheduled in the message that also puts its media on it.

"An Instagram post with the newest file of my library, tomorrow at 10" is a create with its ``place`` and an edit of
"$1": the create placed the post before the edit ran, the publish check read a post with no media and the reply said
it can't be scheduled. ``placed_later`` schedules it after the batch's last change of it. The executor, the create's
placing, the library edit and the schedule are the real ones, on the real database; only the writer is stood in for.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from functools import partial

import pytest

from app.agents.graph.agent_v2 import executor, placed_later
from app.agents.graph.agent_v2.actions import Batch
from app.agents.graph.agent_v2.adapters import ActionResult, post_plan
from app.agents.graph.agent_v2.apply_tool import BATCH_KEY
from app.agents.graph.pipeline.create_place import create_place_node, remember_plan_actions
from app.agents.graph.pipeline.last_created import PENDING_CREATED_KEY
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.shared.constants import TURN_RECORD_KEY
from app.models.media_asset import MediaAsset
from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.scheduled_post import ScheduledPost
from app.services.studio_placement import MCP_RUN_KEY
from tests.factories import make_credit_purchase, make_user, make_x_connection
from tests.factories.connections import make_connection
from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

DAY = (datetime.now(timezone.utc) + timedelta(days=2)).replace(hour=10, minute=0, second=0, microsecond=0)
LATER = DAY + timedelta(days=1)


def _local(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M")


def _create(*at: datetime, count: int = 1, **extra) -> dict:
    return {"kind": "create", "brief": "Tea", "count": count,
            "place": {"where": "at", "publish": True, "at": [_local(a) for a in at]}, **extra}


@pytest.fixture
def account(db, fake_redis, r2, monkeypatch, request):  # noqa: F811
    platform = getattr(request, "param", "instagram")
    monkeypatch.setattr("app.tasks.publisher.publish_post_task.delay", lambda **kw: None)
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    make = make_x_connection if platform == "x" else partial(make_connection, platform=platform)
    conn = make(db, user, platform_user_id="1", platform_username="me")
    file = MediaAsset(user_id=user.id, r2_key=f"{user.id}/library/tea.jpg", public_url="http://media/library/tea.jpg",
                      media_type="image", mime_type="image/jpeg", file_size=1000, file_name="tea.jpg",
                      width=1080, height=1080)
    db.add(file)
    db.commit()
    return user, conn, file


@pytest.fixture
def turn(account, monkeypatch):
    """Runs a batch: ``(the reply, the state)``."""
    user, conn, _file = account
    platform = conn.platform

    async def english(state, text, **_kw):
        return text

    async def create(ctx, action, made=None):
        ids = [f"n{n}" for n in range(1, action.count + 1)]
        for n, pid in enumerate(ids, 1):
            ctx.state[f"_pending_post:{pid}"] = {
                "id": pid, "post": f"Post number {n} about tea", "parts": None, "social_connection_id": str(conn.id),
                "content_platform": platform, "updated_at": "2026-11-15T08:00:00+00:00", "planned_ordinal": n}
        ctx.state[PENDING_CREATED_KEY] = {"request": "x", "post_ids": ids, "count": len(ids)}
        remember_plan_actions(ctx.state, PostPlan.model_validate(post_plan(ctx.state, action)))
        event = await create_place_node(ctx, {"created": len(ids), "notes": []})
        yield ActionResult(ok=True, noop=False, text="\n".join(event.output.get("notes") or []), post_ids=ids)

    monkeypatch.setattr("app.agents.graph.reply_language.localize_reply", english)
    monkeypatch.setitem(executor.ADAPTERS, "create", create)

    async def run(*actions: dict) -> tuple[str, dict]:
        state = {"posts": [], "_noop": False, "_user_id": str(user.id), "_session_id": "chat-1", "_timezone": "UTC",
                 "_turn_message": "post it", "social_connection_id": str(conn.id),
                 "social_connection_ids": [str(conn.id)], "social_connection_platform": platform,
                 BATCH_KEY: {"turn": "i1", "actions": list(actions), "message": "", "said_beside": False}}
        events = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
        said = [p.text for e in events if e.content for p in e.content.parts or [] if p.text]
        return said[-1] if said else "", state

    return run


def _queued(db) -> list[datetime]:
    db.expire_all()
    return sorted(r.scheduled_at.replace(tzinfo=timezone.utc) for r in db.query(ScheduledPost).all())


@pytest.mark.db
async def test_the_post_is_scheduled_once_its_library_file_is_on_it(db, account, turn):
    _user, _conn, file = account
    reply, _state = await turn(_create(DAY), {"kind": "edit", "targets": ["$1"], "library_file": str(file.id)})

    [row] = db.query(ScheduledPost).all()
    assert _queued(db) == [DAY], reply
    assert [m.asset_id for m in db.query(PostMedia).filter(PostMedia.post_id == row.post_id)] == [file.id]
    assert "can't be scheduled" not in reply and "Scheduled post 1" in reply, reply


@pytest.mark.db
async def test_its_settings_go_out_with_it(db, account, turn):
    """No draft exists yet when the settings are set: the draft the schedule saves carries them."""
    _user, conn, file = account
    story = {"key": "post_type", "value": "story"}
    reply, _state = await turn(_create(DAY), {"kind": "edit", "targets": ["$1"], "library_file": str(file.id)},
                               {"kind": "schedule", "op": "set_settings", "targets": ["$1"], "settings": [story]})
    [row] = db.query(ScheduledPost).all()
    assert _queued(db) == [DAY], reply
    assert "story" in str(db.get(Post, row.post_id).per_connection_settings), reply


@pytest.mark.db
async def test_a_file_that_did_not_go_on_leaves_the_post_unscheduled(db, account, turn):
    async def failed(ctx, action, made=None):
        yield ActionResult(ok=False, noop=True, text="That file is gone.", code="not_found")

    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(executor.ADAPTERS, "edit", failed)
        reply, _state = await turn(_create(DAY), {"kind": "edit", "targets": ["$1"], "library_file": "x"})
    assert _queued(db) == [] and executor.SKIPPED_LINE in reply


@pytest.mark.db
@pytest.mark.parametrize("account", ["x"], indirect=True)
async def test_each_post_keeps_its_own_time_and_one_past_them_is_asked(db, account, turn):
    _user, _conn, file = account
    reply, _state = await turn(_create(DAY, LATER, count=3),
                               {"kind": "edit", "targets": ["$1"], "library_file": str(file.id)})
    assert _queued(db) == [DAY, LATER], reply
    assert "Which time" in reply, reply


def _plan(*raw: dict, held=(), **state) -> dict:
    return placed_later.plan(state, Batch.model_validate({"actions": list(raw)}).actions, list(raw), set(held))


EDIT = {"kind": "edit", "targets": ["$1"], "photos": [1]}
SETTINGS = {"kind": "schedule", "op": "set_settings", "targets": ["$1"], "settings": [{"key": "post_type", "value": "story"}]}


@pytest.mark.unit
def test_a_create_waits_for_the_last_change_of_its_own_post_and_no_other():
    repeat = {"kind": "repeat", "target": "$1", "every": "week"}
    assert _plan(_create(DAY), EDIT, SETTINGS, repeat) == {1: 3}
    assert _plan(_create(DAY), repeat) == {} and _plan(_create(DAY)) == {}
    assert _plan({"kind": "edit", "targets": ["2"], "photos": [1]}, _create(DAY)) == {}
    drawn = _create(DAY, image={"prompts": ["A teapot"]})
    assert _plan(drawn) == {1: 1}  # its picture is drawn after the create's own placing


@pytest.mark.unit
def test_a_create_a_later_action_sends_says_no_when_you_schedule():
    def sent(place, *later: dict, **state) -> bool:
        raw = [{"kind": "create", "brief": "Tea", **place}, *later]
        return placed_later.sent_later(state, 1, Batch.model_validate({"actions": raw}).actions[0], raw)

    schedule = {"kind": "schedule", "op": "schedule", "targets": ["$1"], "at": _local(DAY)}
    assert sent({}, EDIT, schedule) and sent({}, {"kind": "publish", "target": "$1"})
    assert not sent({}, SETTINGS) and not sent({}, {**schedule, "targets": ["2"]})
    assert not sent({}, schedule, placement_default={"kind": "drafts"})  # saved by its own placing


@pytest.mark.unit
def test_a_placing_that_waits_elsewhere_stays_there():
    assert _plan(_create(DAY), EDIT, held=[1]) == {}
    assert _plan(_create(DAY, slides=4), EDIT) == {}
    assert _plan({**_create(DAY), "place": {"where": "drafts"}}, EDIT) == {}
    assert _plan(_create(DAY), EDIT, **{TURN_RECORD_KEY: {"task_id": "t", MCP_RUN_KEY: True}}) == {}
