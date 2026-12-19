"""A post generation in a test, its turn played by hand."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import timedelta

from app.models.agent_request import AgentRequest
from app.models.assistant_request import AssistantRequest
from app.models.post_generation import PostGeneration, PostGenerationPost
from app.services import generation_scope, post_generations, turn_credits
from app.services.turn_finish import bill_turn

POST = {"post:p1": {"part": "posts"}}


def make_generation(db, user, *, session_id: str = "s1", payload=None, **kw) -> PostGeneration:
    """A generation whose turn is in the queue."""
    claim = post_generations.claim(db, user.id, created_via="mcp", payload=payload or {"request": "one post"}, **kw)
    post_generations.begin_dispatch(db, claim.generation.id, claim.token, session_id)
    db.refresh(claim.generation)
    return claim.generation


@contextmanager
def running(user, row):
    """The turn of ``row`` as its worker runs it."""
    post_generations.mark_running(row.id)
    with generation_scope.bound(row.id), turn_credits.metered(user.id):
        yield


async def act(state: dict, acts: dict):
    """An act reserved and done, charged to the turn; the refusal instead when there is one."""
    hold = await turn_credits.reserve(acts)
    if not isinstance(hold, turn_credits.Shortfall):
        hold.settle(state, acts)
    return hold


def ends(db, user, row, state=None, *, merged=True, status="success", **kw) -> PostGeneration:
    """The turn's end, as ``turn_finish`` writes it."""
    parts = turn_credits.parts_of(turn_credits.charged(state)) if state is not None else kw.pop("parts", None)
    assert bill_turn(row.task_id, str(user.id), row.session_id or "s1", status=status, parts=parts, merged=merged, **kw)
    db.expire_all()
    return db.get(PostGeneration, row.id)


def text_row(db, row) -> AgentRequest:
    db.expire_all()
    return db.query(AgentRequest).filter(AgentRequest.task_id == row.task_id).one()


def receipts_of(db, row) -> list[PostGenerationPost]:
    db.expire_all()
    return (db.query(PostGenerationPost).filter(PostGenerationPost.generation_id == row.id)
            .order_by(PostGenerationPost.created_at).all())


def made_by(db, row, post) -> None:
    """``post`` as one ``row``'s run created."""
    db.add(PostGenerationPost(generation_id=row.id, post_id=post.id, kind="created",
                              save_key=f"{row.id}:created:{post.id}", post_version="v"))
    db.commit()


def formats_of(db, row) -> list[str]:
    db.expire_all()
    return [r.status for r in db.query(AssistantRequest).filter(AssistantRequest.generation_id == row.id)]


def board_post(n: int = 1, conn=None, text: str = "Post about tea", **over) -> dict:
    return {"id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"p{n}")), "post": f"{text} {n}", "parts": None,
            "social_connection_id": str(conn.id) if conn is not None else None,
            "updated_at": "2026-12-01T08:00:00+00:00", **over}


def saved_answer(user, rows: list[dict], *, transport: str = "mcp") -> dict:
    """What ``generate_post`` answers of these saved board posts (their drafts' facts and the note)."""
    from types import SimpleNamespace

    from app.database import SessionLocal
    from app.mcp import generation_ops
    from app.models.post_generation import SUCCEEDED

    db = SessionLocal()
    try:
        row = make_generation(db, user, client_key=str(uuid.uuid4()))
        for n, board in enumerate(rows):
            post_id = uuid.UUID(board["saved_draft_id"])
            db.add(PostGenerationPost(generation_id=row.id, post_id=post_id, kind="created",
                                      save_key=f"{row.id}:{n}", post_version="v",
                                      created_at=row.claimed_at + timedelta(seconds=n)))
            db.flush()
        row.status = SUCCEEDED
        db.commit()
        caller = SimpleNamespace(user_id=user.id, transport=transport)
        return generation_ops.answer(caller, row.id, {"posts": rows})
    finally:
        db.close()
