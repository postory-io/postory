"""Thread waits are structured edits, preserved through the board and its draft."""
import asyncio
from copy import deepcopy

import pytest
from pydantic import ValidationError

from app.agents.graph.agent_v2.actions import PartOp, ThreadAction
from app.agents.graph.agent_v2.edit_adapters import PartsError, thread_plan
from app.agents.graph.pipeline.thread_edits import thread_apply_node
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan, ThreadOperation
from app.agents.shared.constants import NO_REPLAN_KEY
from app.agents.tools.post_core import (
    current_part_delays, thread_add_part_core, thread_delay_part_core,
    thread_edit_part_core, thread_remove_part_core, thread_reorder_parts_core,
)
from app.agents.tools.post_undo import stage_revert
from app.services.sessions.post_updates import merge_post_update
from app.services.posts.parts import parts_by_origin, strings_to_parts, sync_shadow_thread_text
from app.services.studio_drafts import save_session_post, update_session_draft
from tests.factories import make_post, make_post_media, make_post_segment, make_x_connection
from tests.factories.adk_sessions import fake_adk, make_session_post, make_session_state  # noqa: F401
from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.support.fakes.r2 import r2  # noqa: F401


def state(delays=None):
    return {"posts": [{"id": "p", "post": "Root", "parts": ["Root", "Second", "Third"],
                        "is_thread": True, "part_delays": delays, "updated_at": "before"}],
            "archived_posts": [], NO_REPLAN_KEY: True}


def test_delay_ops_follow_sequential_add_and_reorder_without_text_edits():
    action = ThreadAction(kind="thread", target="1", ops=[PartOp(op="add", text="Fourth", delay_seconds=600),
                         PartOp(op="delay", part=2, delay_seconds=120),
                         PartOp(op="reorder", order=[1, 3, 2, 4])])
    plan, _ = thread_plan(action, "p", ["Root", "Second", "Third"])
    delays = [(o["index"], o["delay_seconds"]) for o in plan["operations"] if o["action"] == "delay"]
    assert delays == [(3, 120), (4, 600)]
    assert not any(o["action"] == "edit" for o in plan["operations"])


@pytest.mark.parametrize("delay", [30, -1, 7201])
def test_invalid_waits_rejected_by_the_existing_composer_validator(delay):
    with pytest.raises(ValidationError):
        PartOp(op="delay", part=2, delay_seconds=delay)


@pytest.mark.parametrize("op", [PartOp(op="delay", part=1, delay_seconds=60),
                               PartOp(op="add", at=1, text="New root", delay_seconds=60)])
def test_root_delay_refused_before_any_mutation(op):
    with pytest.raises(PartsError, match="root_delay"):
        thread_plan(ThreadAction(kind="thread", target="1", ops=[op]), "p", ["Root", "Second"])
    # Optional null in the model's root text edit is omission.
    thread_plan(ThreadAction(kind="thread", target="1", ops=[PartOp(op="edit", part=1, text="Root", delay_seconds=None)]),
                "p", ["Root", "Second"])


@pytest.mark.parametrize("old", [None, [], [None], [None, 300]])
def test_partial_legacy_metadata_never_breaks_structural_ops(old):
    s = state(old)
    assert thread_delay_part_core(s, "p", 3, 7200)["success"]
    assert current_part_delays(s["posts"][0]) == [None, 300 if old and len(old) > 1 else None, 7200]
    assert thread_add_part_core(s, "p", "New", 2)["success"]
    assert thread_reorder_parts_core(s, "p", [1, 4, 2, 3])["success"]
    assert s["posts"][0]["part_delays"][1] == 7200
    assert thread_remove_part_core(s, "p", 3)["success"]
    assert thread_edit_part_core(s, "p", 2, "Edited")["success"]
    assert s["posts"][0]["part_delays"][1] == 7200


@pytest.mark.db
@pytest.mark.usefixtures("fake_redis")
def test_delay_only_apply_and_undo_preserve_text_settings_and_saved_segment(db, user, monkeypatch):
    direct = []

    async def versions(ctx, **kw):
        direct.extend(kw["direct_ids"])
        return []

    monkeypatch.setattr("app.agents.graph.pipeline.thread_edits.refresh_edited_versions", versions)
    x = make_x_connection(db, user)
    saved = make_post(db, user, content="Root", is_thread=True, social_connection_id=x.id)
    seg = make_post_segment(db, saved, position=1, content="Second", delay_seconds=300)
    db.commit()
    s = state([None, 300])
    p = s["posts"][0]
    p.update(parts=["Root", "Second"], saved_draft_id=str(saved.id), saved_revision="before",
             social_connection_id=str(x.id), per_connection_settings={str(x.id): {"reply_settings": "everyone"}})
    s["_user_id"] = str(user.id)
    before = deepcopy(p)
    plan = ThreadEditPlan(operations=[ThreadOperation(action="delay", post_id="p", index=2, delay_seconds=600)])
    result = asyncio.run(thread_apply_node(FakeCtx(s), plan)).output
    assert result.get("updated"), result
    assert direct == []  # timing never rewrites another account's text or calls its writer
    db.expire_all()
    assert db.get(type(seg), seg.id).delay_seconds == 600
    assert s["posts"][0]["parts"] == before["parts"]
    assert s["posts"][0]["per_connection_settings"] == before["per_connection_settings"]
    old = s["archived_posts"][0]
    assert old["part_delays"] == [None, 300]
    assert stage_revert(s, "p", old)
    restored = merge_post_update(s["posts"][0], s["_pending_update:p"], "now")
    update_session_draft(db, user, s, restored, saved)
    db.expire_all()
    assert db.get(type(seg), seg.id).delay_seconds == 300
    assert restored["parts"] == ["Root", "Second"]
    assert thread_delay_part_core(s, "p", 2, 0)["success"]
    assert s["posts"][0]["part_delays"] == [None, None]


@pytest.mark.db
def test_new_draft_shadow_and_origin_keep_waits(db, user):
    x = make_x_connection(db, user)
    s = state([None, 300, 900])
    s["social_connection_id"] = str(x.id)
    p = s["posts"][0]
    saved = save_session_post(db, user, s, p).post
    assert [g.delay_seconds for g in sorted(saved.segments, key=lambda g: g.position)] == [300, 900]
    original = sorted(saved.segments, key=lambda g: g.position)
    keyed = parts_by_origin(db, saved, ["Root", "Third", "New", "Second"], user.id,
                            [1, 3, None, 2], delays=[None, 900, 60, 300])
    assert [k.delay_seconds for k in keyed] == [None, 900, 60, 300]
    assert keyed[1].id == original[1].id and keyed[3].id == original[0].id
    sync_shadow_thread_text(db, saved, [k.content for k in keyed], user.id, [1, 3, None, 2],
                            delays=[None, 900, 60, 300])
    db.commit()
    db.expire_all()
    assert [g.delay_seconds for g in sorted(saved.segments, key=lambda g: g.position)] == [900, 60, 300]


def test_string_adapter_keeps_media_only_slots_with_their_waits():
    parts = strings_to_parts(["Root", "", "Last"], "Root", [None, 60, 900])
    assert [(p.content, p.delay_seconds) for p in parts] == [("Root", None), ("", 60), ("Last", 900)]


@pytest.mark.db
@pytest.mark.usefixtures("r2")
def test_media_only_parts_keep_slots_delays_and_media_when_saving(db, user):
    from app.services import r2_storage

    r2_storage.upload_bytes("library/root.mp4", b"video", "video/mp4")
    r2_storage.upload_bytes("library/middle.png", b"image", "image/png")
    x = make_x_connection(db, user)
    shadow = make_post(db, user, content="", is_thread=True, status="session_shadow", social_connection_id=x.id)
    middle = make_post_segment(db, shadow, position=1, content="", delay_seconds=300)
    make_post_segment(db, shadow, position=2, content="Last", delay_seconds=900)
    make_post_media(db, shadow, media_type="video", r2_key="library/root.mp4")
    make_post_media(db, shadow, segment_id=middle.id, r2_key="library/middle.png")
    db.commit()
    p = {"id": "p", "post": "", "parts": ["", "", "Last"], "is_thread": True,
         "part_delays": [None, 300, 900], "db_post_id": str(shadow.id), "social_connection_id": str(x.id)}
    s = {"posts": [p], "social_connection_id": str(x.id)}
    assert thread_delay_part_core(s, "p", 2, 600)["success"]
    assert s["posts"][0]["parts"] == ["", "", "Last"]
    saved = save_session_post(db, user, s, p).post
    db.expire_all()
    segments = sorted(saved.segments, key=lambda g: g.position)
    assert saved.content == ""
    assert [(g.content, g.delay_seconds) for g in segments] == [("", 600), ("Last", 900)]
    assert len(segments[0].media) == 1
    from app.services.sessions.draft_pull import draft_card, pull_drafts
    p.update(saved_draft_id=str(saved.id), saved_revision=p["updated_at"])
    pulled, _, _ = pull_drafts(s, {"p": draft_card(saved)})
    assert pulled[0]["parts"] == ["", "", "Last"]
    assert pulled[0]["part_delays"] == [None, 600, 900]


@pytest.mark.db
def test_legacy_shadow_waits_are_exposed_without_overwriting_board(db, user):
    from app.services.sessions.board_view import read_board, turn_board
    shadow = make_post(db, user, content="Root", status="session_shadow", is_thread=True)
    make_post_segment(db, shadow, position=1, content="Second", delay_seconds=600)
    db.commit()
    old = {"_user_id": str(user.id), "posts": [{"id": "p", "post": "Root", "parts": ["Root", "Second"],
            "db_post_id": str(shadow.id)}]}
    assert read_board(old)["shadow_delays"] == {"p": [None, 600]}
    assert turn_board(old)["shadow_delays"] == {"p": [None, 600]}
    assert "part_delays" not in old["posts"][0]


@pytest.mark.db
@pytest.mark.usefixtures("fake_redis")
def test_first_studio_turn_legacy_add_forwards_new_comment_wait(db, user):
    s = state([None, 300, 900])
    s["_user_id"] = str(user.id)
    plan = ThreadEditPlan(operations=[
        ThreadOperation(action="add", post_id="p", content="A delayed comment.", delay_seconds=600),
        ThreadOperation(action="delay", post_id="p", index=2, delay_seconds=0),
        ThreadOperation(action="delay", post_id="p", index=3, delay_seconds=1200),
    ])
    out = asyncio.run(thread_apply_node(FakeCtx(s), plan)).output
    assert out.get("updated"), out
    assert s["posts"][0]["part_delays"] == [None, None, 1200, 600]
    assert s["posts"][0]["parts"] == ["Root", "Second", "Third", "A delayed comment."]


@pytest.mark.db
def test_composer_omitted_waits_follow_segment_ids_and_history_not_text(db, user):
    from app.schemas.session import UpdateSessionPostRequest
    from app.services.sessions.card_edit import _apply_parts
    from app.services.sessions.posts import _content_of

    post = make_post(db, user, content="Root", status="session_shadow", is_thread=True)
    second = make_post_segment(db, post, position=1, content="Second", delay_seconds=300)
    third = make_post_segment(db, post, position=2, content="Third", delay_seconds=900)
    db.commit()
    board = state([None, 300, 900])["posts"][0]
    board["db_post_id"] = str(post.id)
    data = UpdateSessionPostRequest(parts=[{"content": "Root"}, {"id": third.id, "content": "Third"},
                                          {"id": second.id, "content": "Second"}])
    _apply_parts(db, user, board, data, {"parts"})
    assert board["part_delays"] == [None, 900, 300]
    before = _content_of(board)
    board["part_delays"] = [None, 600, 300]
    assert _content_of(board) != before


def test_router_instruction_and_schema_name_natural_own_comments_as_thread_changes():
    from app.agents.graph.intent_router import _INTENT_ROUTER_INSTRUCTION
    from app.agents.graph.route_decision import RouteDecision

    instruction = _INTENT_ROUTER_INSTRUCTION
    section = instruction.split("1. THREAD STRUCTURE FIRST.", 1)[1].split("2. CALENDAR.", 1)[0]
    assert "OWN FOLLOW-UP COMMENT" in section
    assert "ten minutes after this X post is published" in section
    assert "Leave everything as a draft" in section
    assert "edit_requested=true, thread_structure=true" in section
    schema = RouteDecision.model_json_schema()["properties"]
    assert "follow-up waits" in schema["edit_requested"]["description"]
    assert "FIRST comment under a single root post" in schema["thread_structure"]["description"]


@pytest.mark.parametrize("intent", ["MANAGE", "SCHEDULE"])
def test_natural_comment_wait_with_draft_or_schedule_routes_structural_edit_first(intent):
    from app.agents.graph.route_decision import RouteDecision
    from app.agents.graph.routing import route_mapper
    from app.agents.graph.pipeline.edit_first import then_branch

    change = "Add a comment with the link https://example.com/t363 ten minutes after this X post is published"
    s = {"_turn_message": change + ". Keep the root text and image. Leave everything as a draft.",
         "mode": {"slug": "auto"}, "posts": [{"id": "p", "post": "Original root", "parts": None,
         "db_post_id": "media-shadow", "per_connection_settings": {"x1": {"reply_settings": "everyone"}}}]}
    before = deepcopy(s["posts"])
    decision = RouteDecision(intent=intent, thread_structure=True, edit_requested=True, edit_quote=change)
    assert route_mapper(FakeCtx(s), decision.model_dump()).actions.route == "THREAD_EDIT"
    assert then_branch(s) == intent
    assert s["posts"] == before


def test_plain_natural_comment_routes_thread_but_plain_draft_save_stays_manage():
    from app.agents.graph.route_decision import RouteDecision
    from app.agents.graph.routing import route_mapper

    s = {"_turn_message": "Add a comment ten minutes after this post.", "mode": {"slug": "auto"},
         "posts": [{"id": "p", "post": "Original root"}]}
    decision = RouteDecision(intent="THREAD_EDIT", thread_structure=True)
    assert route_mapper(FakeCtx(s), decision.model_dump()).actions.route == "THREAD_EDIT"
    plain = {**s, "_turn_message": "Save this draft."}
    assert route_mapper(FakeCtx(plain), RouteDecision(intent="MANAGE").model_dump()).actions.route == "MANAGE"


@pytest.mark.db
@pytest.mark.usefixtures("fake_redis")
@pytest.mark.parametrize("save_ok", [True, False])
async def test_completed_comment_handoff_saves_real_draft_or_reports_real_save_failure(db, user, monkeypatch, save_ok):
    from app.agents.graph.finalize import edit_finalize_node
    from app.agents.graph.manage_finalize import manage_finalize_node
    from app.agents.graph.pipeline import edit_first, manage
    from app.agents.graph.pipeline.manage_after_edit import completed_edit
    from app.agents.graph.pipeline.manage_schemas import ManageOperation, ManagePlan
    from app.agents.graph.route_decision import RouteDecision
    from app.agents.shared.constants import NO_REWRITE_KEY
    from app.models.post import Post

    async def localize(_state, text, verbatim=None, **_kw):
        for key, value in (verbatim or {}).items():
            text = text.replace(key, value)
        return text

    facts_seen = {}

    async def reply(_state, **kw):
        facts_seen.update(kw["facts"])
        return None  # exercise the deterministic fallback, no model call

    monkeypatch.setattr("app.agents.graph.reply_language.localize_reply", localize)
    monkeypatch.setattr("app.agents.graph.manage_finalize.localize_reply", localize)
    monkeypatch.setattr("app.agents.graph.manage_finalize.written_reply", reply)
    x = make_x_connection(db, user)
    shadow = make_post(db, user, content="Original root", status="session_shadow", social_connection_id=x.id)
    db.commit()
    change = "Add a comment with the link https://example.com/t363 ten minutes after this X post is published"
    remaining = "Leave everything as a draft"
    s = {"_user_id": str(user.id), "_turn_message": change + ". " + remaining + ".", NO_REPLAN_KEY: True,
         NO_REWRITE_KEY: True, "social_connection_id": str(x.id), "selected_post_id": "p", "archived_posts": [],
         "posts": [{"id": "p", "post": "Original root", "parts": None, "part_delays": [None],
                    "db_post_id": str(shadow.id), "social_connection_id": str(x.id)}]}
    decision = RouteDecision(intent="MANAGE", edit_requested=True, thread_structure=True,
                             edit_quote=change, manage_quote=remaining)
    assert edit_first.start(s, "MANAGE", decision.model_dump()) == "THREAD_EDIT"
    assert completed_edit(s) == {}  # not completed yet
    plan = ThreadEditPlan(operations=[ThreadOperation(action="add", post_id="p", content="https://example.com/t363",
                                                      their_words=True, delay_seconds=600)])
    changed = (await thread_apply_node(FakeCtx(s), plan)).output
    assert (await edit_finalize_node(FakeCtx(s), changed)).actions.route == "MANAGE"
    current = completed_edit(s)
    assert current["completed"] is True
    assert current["current_posts"][0]["part_delays"] == [None, 600]
    assert current["current_posts"][0]["saved_draft_id"] is None
    payload = manage.manage_context_node(FakeCtx(s), None).output
    assert "POST CHANGE ALREADY COMPLETED" in payload
    assert payload.endswith("The only instruction is this user message:\n" + remaining)
    assert '"part_delays": [null, 600]' in payload

    if not save_ok:
        async def failed_save(_state, _op):
            return {"success": False, "error": "Storage unavailable."}
        monkeypatch.setattr(manage, "save_draft_op", failed_save)
    summary = (await manage.manage_apply_node(FakeCtx(s), ManagePlan(operations=[
        ManageOperation(action="save_to_drafts", post_id="p")]))).output
    final = await manage_finalize_node(FakeCtx(s), summary)
    text = "".join(p.text or "" for p in final.message.parts)
    assert "Updated post 1" in text
    assert facts_seen["completed_post_edit"]["completed"] is True
    if save_ok:
        assert summary["done"] == 1 and summary["failed"] == 0
        saved_id = s["posts"][0]["saved_draft_id"]
        db.expire_all()
        saved = db.get(Post, __import__("uuid").UUID(saved_id))
        assert saved.status == "draft" and saved.content == "Original root"
        assert [(part.content, part.delay_seconds) for part in saved.segments] == [("https://example.com/t363", 600)]
        assert facts_seen["completed_post_edit"]["current_posts"][0]["saved_draft_id"] == saved_id
    else:
        assert summary["done"] == 0 and summary["failed"] == 1
        assert s["posts"][0].get("saved_draft_id") is None
        assert "Storage unavailable." in text
        assert "Storage unavailable." in facts_seen["failures"]


@pytest.mark.usefixtures("fake_redis")
def test_undo_of_a_hand_edit_brings_the_thread_waits_back(client, db, fake_adk, user, as_user):
    from app.agents.tools.post_undo import undo_targets

    card = make_session_post(post="Root", parts=["Root", "Second"], is_thread=True, part_delays=[None, 300])
    sid = fake_adk.seed(user.id, state=make_session_state(posts=[card], _user_id=str(user.id)))

    resp = client.put(f"/api/sessions/{sid}/posts/{card['id']}", json={"post": "Root, by hand"}, headers=as_user)
    assert resp.status_code == 200, resp.text
    state = fake_adk.raw_state(user.id, sid)
    [(post_id, version)] = undo_targets(state)["revert"]
    assert version["part_delays"] == [None, 300]
    assert stage_revert(state, post_id, version)
    assert state[f"_pending_update:{post_id}"]["part_delays"] == [None, 300]


def test_management_residual_is_quote_checked_and_never_used_pending_or_next_turn():
    from app.agents.graph.pipeline import edit_first
    from app.agents.graph.pipeline.manage_after_edit import completed_edit, remaining_request
    from app.agents.graph.pipeline.usage_state import EDIT_DONE_KEY

    s = {"_turn_message": "Add a comment. Leave everything as a draft.",
         "posts": [{"id": "p", "post": "Root"}]}
    decision = {"edit_requested": True, "thread_structure": True, "edit_quote": "Add a comment",
                "manage_quote": "Leave everything as a draft"}
    assert edit_first.start(s, "MANAGE", decision) == "THREAD_EDIT"
    assert remaining_request(s) == s["_turn_message"]
    s[EDIT_DONE_KEY] = True
    assert remaining_request(s) == "Leave everything as a draft"
    edit_first.start_turn(s)
    assert s[edit_first.MANAGE_REQUEST_KEY] is None
    assert completed_edit(s) == {}
    s["_turn_message"] = "Show history"
    assert edit_first.start(s, "MANAGE", {}) is None
    assert remaining_request(s) == "Show history"
    s["_turn_message"] = "Add a comment. Leave everything as a draft."
    decision["manage_quote"] = "Delete every post"
    edit_first.start(s, "MANAGE", decision)
    s[EDIT_DONE_KEY] = True
    assert s[edit_first.MANAGE_REQUEST_KEY] is None
    assert remaining_request(s) == s["_turn_message"]
    edit_first.start(s, "SCHEDULE", {**decision, "manage_quote": "Leave everything as a draft"})
    s[EDIT_DONE_KEY] = True
    assert completed_edit(s) == {}
    assert remaining_request(s) == s["_turn_message"]
