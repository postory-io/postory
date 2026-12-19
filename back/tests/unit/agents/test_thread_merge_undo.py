"""(owner walk): a merge keeps both parts' media; a removed part's media can come back by undo;
the receipt says when a removed part took media with it.

F3: "merge the last two parts" came as edit part 2 + remove part 3, and part 3's chat photo was deleted with its
segment. A ``merge`` op now puts both parts' media on the merged part, the earlier part's first.
F4: "undo that" brought the text back but not the photo. A removed part's media are kept (unplaced), and the thread
edit is recorded for the media undo, which lays the card out by part again once the text is back.
F5: "Part 3's photo came off with it; it's still in your media library." — the library clause only when the library
keeps the file. ``SessionLocal`` paths write through their own session: ``db.expire_all()`` shows what they wrote.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest

from app.agents.graph.agent_v2.actions import PartOp
from app.agents.graph.agent_v2.edit_adapters import part_ops
from app.agents.graph.pipeline import media_undo
from app.agents.graph.pipeline.thread_edits import thread_apply_node
from app.agents.graph.pipeline.thread_part_media import PART_MERGES_KEY
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan, ThreadOperation
from app.agents.shared.constants import NO_REPLAN_KEY
from app.models.media_asset import MediaAsset
from app.models.post_media import PostMedia
from tests.factories import make_post, make_post_media, make_post_segment, make_x_connection
from tests.factories.adk_sessions import make_session_post
from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

TEXTS = ["Alpha part one.", "Beta part two.", "Gamma part three."]


def test_a_merge_op_joins_two_parts_and_names_the_merged_ones():
    merges: dict = {}
    planned, fixed = part_ops([PartOp(op="merge", part=2)], 3, list(TEXTS), merges)
    assert planned == [{"action": "edit", "index": 2, "content": "Beta part two.\n\nGamma part three."},
                       {"action": "remove", "index": 3}]
    assert merges == {2: [3]} and fixed == []
    merges = {}
    planned, _ = part_ops([PartOp(op="merge", part=1, text="Alpha and beta.")], 3, list(TEXTS), merges)
    assert planned[0] == {"action": "edit", "index": 1, "content": "Alpha and beta."} and merges == {1: [2]}
    # Edit + remove stays a delete: nothing merged.
    merges = {}
    part_ops([PartOp(op="edit", part=2, text="B and C."), PartOp(op="remove", part=3)], 3, list(TEXTS), merges)
    assert merges == {}


def _asset(db, user) -> MediaAsset:
    asset = MediaAsset(user_id=user.id, r2_key=f"library/{uuid.uuid4()}.png", public_url="https://x/y.png",
                       media_type="image", mime_type="image/png", file_size=10, file_name="photo.png")
    db.add(asset)
    db.flush()
    return asset


def _thread(db, user, status="session_shadow", library=False, **extra):
    post = make_post(db, user, content=TEXTS[0], status=status, is_thread=True, **extra)
    two = make_post_segment(db, post, content=TEXTS[1], position=1)
    three = make_post_segment(db, post, content=TEXTS[2], position=2)
    asset = _asset(db, user) if library else None
    media = {1: make_post_media(db, post).id, 2: make_post_media(db, post, segment_id=two.id).id,
             3: make_post_media(db, post, segment_id=three.id, **({"asset_id": asset.id} if asset else {})).id}
    db.commit()
    return post, media


def _layout(db, post) -> list[tuple[str, list]]:
    db.expire_all()
    rows = db.query(PostMedia).filter(PostMedia.post_id == post.id, PostMedia.unplaced.is_(False)).order_by(
        PostMedia.position).all()
    segments = sorted(post.segments, key=lambda s: s.position)
    out = [(post.content, [r.id for r in rows if r.segment_id is None])]
    return out + [(s.content, [r.id for r in rows if r.segment_id == s.id]) for s in segments]


def _state(user, shadow=None, draft=None, x=None):
    post = make_session_post(post=TEXTS[0], parts=list(TEXTS), is_thread=True,
                             db_post_id=str(shadow.id) if shadow else None,
                             **({"saved_draft_id": str(draft.id), "social_connection_id": str(x.id)}
                                if draft is not None else {}))
    post["id"] = "t1"
    if draft is not None:
        post["saved_revision"] = post["updated_at"]
    return {"_user_id": str(user.id), "posts": [post], "archived_posts": [], NO_REPLAN_KEY: True,
            **({"social_connection_id": str(x.id)} if x is not None else {})}


def _apply(state, ops, merges=None):
    state[PART_MERGES_KEY] = {"t1": merges} if merges else None
    plan = ThreadEditPlan(operations=[ThreadOperation(post_id="t1", **op) for op in ops])
    return asyncio.run(thread_apply_node(FakeCtx(state), plan)).output


def _undo(state, texts):
    """What ``manage_undo`` does after ``stage_revert`` put the text back: the media half."""
    state["_pending_update:t1"] = {"post_id": "t1", "content": texts[0], "parts": list(texts)}
    entries = list(state[media_undo.TURN_MEDIA_UNDO_KEY])
    assert entries and entries[0]["thread"] is True
    return asyncio.run(media_undo.restore_media(state, entries))


MERGE = [{"action": "edit", "index": 2, "content": f"{TEXTS[1]}\n\n{TEXTS[2]}"}, {"action": "remove", "index": 3}]


def test_a_merge_keeps_both_parts_media_and_undo_lays_them_out_again(db, user, fake_redis, r2):
    shadow, media = _thread(db, user)
    state = _state(user, shadow=shadow)
    out = _apply(state, MERGE, {"2": [3]})
    assert out.get("updated"), out
    merged = f"{TEXTS[1]}\n\n{TEXTS[2]}"
    assert _layout(db, shadow) == [(TEXTS[0], [media[1]]), (merged, [media[2], media[3]])]
    assert not any("came off" in n for n in out.get("notes") or [])
    done, notes = _undo(state, TEXTS)
    assert done == ["t1"] and notes == []
    assert _layout(db, shadow) == [(TEXTS[0], [media[1]]), (TEXTS[1], [media[2]]), (TEXTS[2], [media[3]])]


def test_a_removed_parts_media_is_kept_said_and_back_on_undo(db, user, fake_redis, r2):
    shadow, media = _thread(db, user)
    state = _state(user, shadow=shadow)
    out = _apply(state, [{"action": "remove", "index": 3}])
    assert out.get("updated"), out
    assert _layout(db, shadow) == [(TEXTS[0], [media[1]]), (TEXTS[1], [media[2]])]
    row = db.get(PostMedia, media[3])
    assert row is not None and row.unplaced is True  # kept for the undo, not cascaded away
    # No library file: the receipt does not promise one.
    assert "Part 3's photo came off with it." in out["notes"]
    _undo(state, TEXTS)
    assert _layout(db, shadow) == [(TEXTS[0], [media[1]]), (TEXTS[1], [media[2]]), (TEXTS[2], [media[3]])]


def test_the_receipt_names_the_library_when_it_keeps_the_file(db, user, fake_redis, r2):
    shadow, _media = _thread(db, user, library=True)
    out = _apply(_state(user, shadow=shadow), [{"action": "remove", "index": 3}])
    assert "Part 3's photo came off with it; it's still in your media library." in out["notes"]


def test_a_saved_draft_merge_and_delete_undo(db, user, fake_redis, r2):
    x = make_x_connection(db, user)
    draft, media = _thread(db, user, status="draft", social_connection_id=x.id)
    state = _state(user, draft=draft, x=x)
    assert _apply(state, MERGE, {"2": [3]}).get("updated")
    assert _layout(db, draft)[1][1] == [media[2], media[3]]
    _undo(state, TEXTS)
    assert [m for _t, m in _layout(db, draft)] == [[media[1]], [media[2]], [media[3]]]
    # Delete part 2, then undo: its photo is back on part 2.
    state = _state(user, draft=draft, x=x)
    assert _apply(state, [{"action": "remove", "index": 2}]).get("updated")
    assert [m for _t, m in _layout(db, draft)] == [[media[1]], [media[3]]]
    _undo(state, TEXTS)
    assert [m for _t, m in _layout(db, draft)] == [[media[1]], [media[2]], [media[3]]]
