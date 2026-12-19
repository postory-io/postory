"""A chat thread edit that removes, adds or moves parts keeps each part's media on its part — on a
real media shadow (``thread_apply`` re-homes it at once, the run's later by-order sync keeps it) and on a saved
draft (``write_saved_drafts`` → ``update_session_draft`` by origin); the chat's media read, undo and attach take
any part. ``SessionLocal`` paths write through their own session: ``db.expire_all()`` shows what they wrote.
No model is called.
"""

from __future__ import annotations

import asyncio

import pytest

from app.agents.graph.pipeline.thread_edits import thread_apply_node
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan, ThreadOperation
from app.models.post_media import PostMedia
from app.services.posts import sync_shadow_thread_text
from tests.factories import make_post, make_post_media, make_post_segment, make_x_connection
from tests.factories.adk_sessions import make_session_post
from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

TEXTS = ["Alpha part one.", "Beta part two.", "Gamma part three."]


def _thread(db, user, status="session_shadow", **extra):
    """A three-part post with one image on each part: ``(post, {part number: media id})``."""
    post = make_post(db, user, content=TEXTS[0], status=status, is_thread=True, **extra)
    two = make_post_segment(db, post, content=TEXTS[1], position=1)
    three = make_post_segment(db, post, content=TEXTS[2], position=2)
    media = {1: make_post_media(db, post).id, 2: make_post_media(db, post, segment_id=two.id).id,
             3: make_post_media(db, post, segment_id=three.id).id}
    db.commit()
    return post, media


def _layout(db, post) -> list[tuple[str, list]]:
    """Each part's text and media ids, in order (part 1 = post level)."""
    db.expire_all()
    rows = db.query(PostMedia).filter(PostMedia.post_id == post.id, PostMedia.unplaced.is_(False)).all()
    segments = sorted(post.segments, key=lambda s: s.position)
    out = [(post.content, [r.id for r in rows if r.segment_id is None])]
    out += [(s.content, [r.id for r in rows if r.segment_id == s.id]) for s in segments]
    return out


def _apply(state, ops):
    plan = ThreadEditPlan(operations=[ThreadOperation(post_id="t1", **op) for op in ops])
    return asyncio.run(thread_apply_node(FakeCtx(state), plan)).output


def _state(user, shadow=None, draft=None, x=None):
    post = make_session_post(post=TEXTS[0], parts=list(TEXTS), is_thread=True, db_post_id=str(shadow.id) if shadow
                             else None, **({"saved_draft_id": str(draft.id), "social_connection_id": str(x.id)}
                                           if draft is not None else {}))
    post["id"] = "t1"
    if draft is not None:
        post["saved_revision"] = post["updated_at"]
    from app.agents.shared.constants import NO_REPLAN_KEY

    return {"_user_id": str(user.id), "posts": [post], "archived_posts": [], NO_REPLAN_KEY: True,
            **({"social_connection_id": str(x.id)} if x is not None else {})}


@pytest.mark.parametrize("ops, texts, owners", [
    # delete part 2: part 3's image stays with part 3's text; part 2's goes with its part
    ([{"action": "remove", "index": 2}], [TEXTS[0], TEXTS[2]], [1, 3]),
    # add a part before part 2: the new part holds nothing, the old parts keep theirs
    ([{"action": "add", "position": 2, "content": "New middle."}], [TEXTS[0], "New middle.", TEXTS[1], TEXTS[2]],
     [1, None, 2, 3]),
    # move part 3 first: every image moves with its part (part 1's onto a new segment, part 3's promoted)
    ([{"action": "reorder", "order": [3, 1, 2]}], [TEXTS[2], TEXTS[0], TEXTS[1]], [3, 1, 2]),
    # merge parts 2 and 3 (edit + remove): part 2 keeps its image, part 3's goes with the removed part
    ([{"action": "edit", "index": 2, "content": "Beta part two. Gamma part three."}, {"action": "remove", "index": 3}],
     [TEXTS[0], "Beta part two. Gamma part three."], [1, 2]),
])
def test_media_follow_their_part_on_a_real_shadow(db, user, fake_redis, ops, texts, owners):
    shadow, media = _thread(db, user)
    state = _state(user, shadow=shadow)
    out = _apply(state, ops)
    assert out.get("updated"), out
    want = [(t, [media[o]] if o else []) for t, o in zip(texts, owners)]
    assert _layout(db, shadow) == want
    # The run's by-order sync after the turn (agent_runner) finds the shadow in the new layout: nothing moves.
    sync_shadow_thread_text(db, shadow, state["posts"][0]["parts"], user.id)
    db.commit()
    assert _layout(db, shadow) == want
    assert state["posts"][0].get("media_rev") == 1  # the card re-reads its media


def test_media_follow_their_part_on_a_saved_draft(db, user, fake_redis):
    x = make_x_connection(db, user)
    draft, media = _thread(db, user, status="draft", social_connection_id=x.id)
    state = _state(user, draft=draft, x=x)
    out = _apply(state, [{"action": "remove", "index": 1}])
    assert out.get("updated"), out
    # Part 1 removed: part 2 is promoted with its image; part 1's image is on no part.
    assert _layout(db, draft) == [(TEXTS[1], [media[2]]), (TEXTS[2], [media[3]])]
    assert db.get(PostMedia, media[1]).unplaced is True
    state = _state(user, draft=draft, x=x)
    state["posts"][0]["parts"] = [TEXTS[1], TEXTS[2]]
    out = _apply(state, [{"action": "reorder", "order": [2, 1]}])
    assert _layout(db, draft) == [(TEXTS[2], [media[3]]), (TEXTS[1], [media[2]])]


def test_the_chat_reads_every_parts_media_part_one_first(db, user):
    from app.agents.graph.pipeline import post_media

    shadow, media = _thread(db, user)
    state = _state(user, shadow=shadow)
    read = post_media.read(str(user.id), state)["t1"]
    assert [(m["id"], m["part"]) for m in read] == [(str(media[1]), 1), (str(media[2]), 2), (str(media[3]), 3)]
    assert [m["id"] for m in post_media.on_part(read, 2)] == [str(media[2])]
    # The planners' legacy block lists part 1 alone, so its numbers are what they were.
    state[post_media.POST_MEDIA_KEY] = {"t1": read}
    block = post_media.post_media_block(state)
    assert "1: image" in block and "2: image" not in block


def test_undo_reads_every_part(db, user):
    from app.agents.graph.pipeline import media_undo

    shadow, media = _thread(db, user)
    rows = media_undo.read(str(user.id), _state(user, shadow=shadow))["t1"]["media"]
    assert [(m["id"], m["part"]) for m in rows] == [(str(media[1]), 1), (str(media[2]), 2), (str(media[3]), 3)]


def test_the_v2_media_id_maps_to_its_number_on_any_part():
    from app.agents.graph.agent_v2.actions import EditAction
    from app.agents.graph.agent_v2.edit_adapters import media_fields
    from app.agents.graph.pipeline import post_media

    items = [{"id": "m1", "part": 1}, {"id": "m2", "part": 2}, {"id": "m3", "part": 3}]
    state = {"posts": [{"id": "t1", "post": "A", "parts": ["A", "B", "C"]}], post_media.POST_MEDIA_KEY: {"t1": items}}
    action = EditAction(kind="edit", targets=["1"], remove_media=["m3"], alt_for="m2", alt_text="x")
    fields = media_fields(state, action, "t1")
    assert fields["media_remove"] == [3] and fields["alt_text_for"] == 2
    assert post_media.media_of(state, "t1", 3)["id"] == "m3"


def test_a_media_part_past_the_threads_parts_is_refused_unless_an_earlier_op_adds_it():
    from app.agents.graph.agent_v2.actions import Batch
    from app.agents.graph.agent_v2.validate import check_batch

    state = {"_turn_message": "put photo 1 on part 3", "posts": [{"id": "t1", "post": "A", "parts": ["A", "B"]}],
             "_chat_photo_registry": []}
    edit = {"kind": "edit", "targets": ["1"], "library_file": "f1", "part": 3}
    codes = [e["code"] for e in check_batch(state, Batch.model_validate({"actions": [edit]}).actions, [])]
    assert codes == ["no_such_part"]
    add = {"kind": "thread", "target": "1", "ops": [{"op": "add", "text": "C"}]}
    codes = [e["code"] for e in check_batch(state, Batch.model_validate({"actions": [add, edit]}).actions, [])]
    assert "no_such_part" not in codes


def test_the_receipt_names_the_networks_that_send_only_part_1(monkeypatch):
    from app.agents.graph.pipeline import post_accounts, post_media

    monkeypatch.setattr(post_accounts, "post_accounts", lambda state, post, contexts=True: [
        ("a1", "x", {}), ("a2", "linkedin", {}), ("a3", "youtube", {})])
    line = post_media.no_later_parts_line({}, {"id": "t1"}, 2)
    assert line == "LinkedIn and YouTube send only part 1, so this media won't go there."
    assert post_media.no_later_parts_line({}, {"id": "t1"}, 1) == ""


def test_chat_photos_go_on_the_named_part_and_a_replace_takes_off_only_that_parts(db, user, r2, monkeypatch):
    """"Put photo 1 on part 2", then "use photo 2 instead on part 2": part 1's photo stays; the receipt names the
    part and the networks that send part 1 alone."""
    from app.agents.graph.pipeline import post_accounts, post_media
    from app.agents.graph.pipeline.post_photos import edit_attach_photos
    from app.agents.graph.pipeline.schemas import EditPlan
    from tests.unit.agents.test_chat_photos_on_posts import _photos, _registry

    monkeypatch.setattr(post_accounts, "post_accounts", lambda state, post, contexts=True: [
        ("a1", "x", {}), ("a2", "linkedin", {})])
    rows = _photos(db, user, 3)
    post = make_session_post(id="a", post="One", parts=["One", "Two"], is_thread=True)
    state = {**_registry(rows), "_user_id": str(user.id), "posts": [post]}
    assert asyncio.run(edit_attach_photos(state, EditPlan(photos_add=[3]))) == ["Added photo 3 to post 1."]
    state[post_media.MEDIA_PART_KEY] = 2
    lines = asyncio.run(edit_attach_photos(state, EditPlan(photos_add=[1])))
    assert lines == ["Added photo 1 to part 2 of post 1.",
                     "LinkedIn sends only part 1, so this media won't go there."]
    import uuid

    from app.models.post import Post

    card = db.get(Post, uuid.UUID(state["posts"][0]["db_post_id"]))
    layout = _layout(db, card)
    assert [len(m) for _t, m in layout] == [1, 1]
    lines = asyncio.run(edit_attach_photos(state, EditPlan(photos_add=[2], photos_replace=True)))
    assert lines[0] == "Took the earlier photo off part 2 of post 1." and lines[1] == "Added photo 2 to part 2 of post 1."
    after = _layout(db, card)
    assert after[0][1] == layout[0][1] and len(after[1][1]) == 1 and after[1][1] != layout[1][1]
    # A part the post does not have says so.
    state[post_media.MEDIA_PART_KEY] = 5
    assert asyncio.run(edit_attach_photos(state, EditPlan(photos_add=[1]))) == [
        "The post has no part 5 yet, so nothing was added."]
