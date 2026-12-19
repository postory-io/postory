"""The record of a post generation: its claim, its life and what it costs.

A generation is one ``generate_post`` request (``models.post_generation``). This module
is every transition of its row and its money; its receipts are
``post_generation_receipts``, the run it belongs to ``generation_scope``.

**The claim** (:func:`claim`) is the row itself, made before anything else: the same
``client_key`` with the same payload answers that row, with another one is
:class:`IdempotencyConflict`. A claim whose process died before its turn was queued is
taken over once it is :data:`CLAIM_GRACE_S` old and no turn of it exists (no queue
record, no request row): the taker's :func:`begin_dispatch` is the one that passes, and
the turn it starts has the row's own ``task_id`` — the queue takes a task once and
``agent_requests`` keeps one row per task, so neither a second turn nor a second charge
can come of a retry. A request with files is dispatched by a worker's job once they are
stored (``mcp/generation_media``): its claim is left to it for :data:`MEDIA_GRACE_S`, and
one nobody sends again is ended by the sweep (:func:`lose`).

**The end** (:func:`text_bill` and :func:`finish`, called by ``turn_finish.bill_turn`` on every path a
turn can end by) decides the text's bill and the status from the receipts alone:

=====================  ==============  ====================================
the turn               receipts        text · status
=====================  ==============  ====================================
merged                 some            as any turn · ``succeeded`` (``partial`` when a credit refusal was met)
merged                 none            0 · ``needs_input`` (``failed`` on a refusal)
stopped, failed, lost  some            what its last save had done · ``partial``
stopped, failed, lost  none            0 · ``failed``
=====================  ==============  ====================================

A photo read alone bills nothing here (in the web chat it does). What the last save had
done is ``turn_credits``'s own parts, kept on the receipt. A merged turn whose first
reservation was refused for credits and that did nothing (no finished act, format or image)
ends as a request refused before its turn does: its key freed, its chat not its own any more
(:func:`undone`); what it stored and the chat it made go once the turn let go of its slot,
when nothing happened in that chat since (``generation_media.clear_refused``).

**The credits** (:func:`credits`) are the text row by task id, the generation's
``assistant_requests`` (formats) and its images. ``max_credits`` is held by the three
reservations themselves (:func:`over_budget`), under one lock a generation, over what it
spent and still holds.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Mapping, Optional
from uuid import UUID, uuid4

from sqlalchemy import and_, case, exists, func, literal, or_, select, text, update
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.orm import Session

from app.models.agent_request import AgentRequest
from app.models.assistant_request import AssistantRequest
from app.models.image_generation import ImageGeneration
from app.models.media_video_note import MediaVideoNote
from app.plans import SUBSCRIPTION_PART
from app.models.post_generation import (
    CLAIMED,
    FAILED,
    NEEDS_INPUT,
    NOT_STARTED,
    PARTIAL,
    POST_GENERATION_OPEN,
    QUEUED,
    RUNNING,
    SUCCEEDED,
    PostGeneration,
)
from app.services import generation_scope
from app.services import post_generation_receipts as receipts
from app.services.turn_credits import CREDIT_LIMIT

logger = logging.getLogger(__name__)

#: How long a claim (or a dispatch that never reached the queue) is left to its own process.
CLAIM_GRACE_S = 120
#: The same for a claim with files: over the job's hard limit (``tasks.generation_media.TIME_LIMIT_S``),
#: so a claim that is taken over or ended is never one a worker still holds.
MEDIA_GRACE_S = 300
#: The refusal of a reservation past the request's own ``max_credits``.
BUDGET_EXCEEDED = "budget_exceeded"
IDEMPOTENCY_CONFLICT = "idempotency_conflict"


class IdempotencyConflict(Exception):
    """The caller's key already names another request."""

    code = IDEMPOTENCY_CONFLICT


class NotDispatchable(Exception):
    """The claim is not this caller's any more (taken over, dispatched or ended)."""


@dataclass(frozen=True)
class Claim:
    """``owned``: the caller dispatches it (``token`` is its right to); else it is a replay of
    a request already under way or ended."""

    generation: PostGeneration
    owned: bool
    token: Optional[datetime] = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def payload_hash(payload: Mapping[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# ── The claim ────────────────────────────────────────────────────────────────


def claim(
    db: Session, user_id: UUID, *, created_via: str, payload: Mapping[str, Any], grant_id: Optional[UUID] = None,
    client_key: Optional[str] = None, max_credits: Optional[Any] = None, parent_id: Optional[UUID] = None,
    snapshot: Optional[Mapping[str, Any]] = None,
) -> Claim:
    """The request's row, made or found (module docstring). Commits. ``payload``: what the key
    stands for, by its hash; kept as the request, or ``snapshot`` in its place."""
    digest, now = payload_hash(payload), _now()
    made = db.execute(
        insert(PostGeneration)
        .values(
            id=uuid4(), user_id=user_id, grant_id=grant_id, created_via=created_via, client_key=client_key or None,
            payload_hash=digest, parent_id=parent_id, task_id=str(uuid4()),
            request=json.loads(json.dumps(payload if snapshot is None else snapshot, default=str)), status=CLAIMED,
            max_credits=None if max_credits is None else Decimal(str(max_credits)), claimed_at=now,
        )
        .on_conflict_do_nothing(constraint="uq_post_generations_user_key")
        .returning(PostGeneration.id)
    ).scalar()
    db.commit()
    if made is not None:
        return Claim(db.get(PostGeneration, made), True, now)
    row = (
        db.query(PostGeneration)
        .filter(PostGeneration.user_id == user_id, PostGeneration.client_key == client_key)
        .populate_existing().one_or_none()
    )
    if row is None:  # the winner's key was freed in between (its request refused): the key is this call's
        return claim(db, user_id, created_via=created_via, payload=payload, grant_id=grant_id, client_key=client_key,
                     max_credits=max_credits, parent_id=parent_id, snapshot=snapshot)
    if row.payload_hash != digest:
        raise IdempotencyConflict()
    token = _take_over(db, row)
    db.refresh(row)
    return Claim(row, token is not None, token)


def _take_over(db: Session, row: PostGeneration) -> Optional[datetime]:
    """A stale claim's new token, when this call won it (module docstring)."""
    if not stalled(db, row):
        return None
    token = _now()
    won = db.execute(
        update(PostGeneration)
        .where(PostGeneration.id == row.id, PostGeneration.status == row.status,
               PostGeneration.claimed_at == row.claimed_at)
        .values(status=CLAIMED, claimed_at=token)
        .returning(PostGeneration.id)
    ).scalar()
    db.commit()
    if won is not None:
        logger.warning("[GENERATION] a claim that never reached the queue is taken over generation=%s", row.id)
    return token if won is not None else None


def stalled(db: Session, row: PostGeneration) -> bool:
    """Whether its process died before the turn was queued: nothing runs and nothing is charged; a
    call with its key dispatches it, else it never runs (a poll tells it as not started)."""
    grace = CLAIM_GRACE_S if row.media is None else MEDIA_GRACE_S
    if row.status not in (CLAIMED, QUEUED) or row.claimed_at > _now() - timedelta(seconds=grace):
        return False
    return not turn_exists(db, row)


def turn_exists(db: Session, row: PostGeneration) -> bool:
    """Whether this generation's turn was ever queued: its request row, or its queue record."""
    from app.services.task_redis import get_redis
    from app.services.turn_queue import state_key

    if db.query(AgentRequest.id).filter(AgentRequest.task_id == row.task_id).first() is not None:
        return True
    return bool(get_redis().exists(state_key(row.task_id)))


def begin_dispatch(db: Session, generation_id: UUID, token: datetime, session_id: str) -> str:
    """``claimed`` → ``queued`` for the caller that holds ``token``; the turn's task id. Commits,
    before the turn is put in the queue. Raises :class:`NotDispatchable`."""
    task_id = db.execute(
        update(PostGeneration)
        .where(PostGeneration.id == generation_id, PostGeneration.status == CLAIMED,
               PostGeneration.claimed_at == token)
        .values(status=QUEUED, session_id=session_id, claimed_at=_now())
        .returning(PostGeneration.task_id)
    ).scalar()
    db.commit()
    if task_id is None:
        raise NotDispatchable(str(generation_id))
    return task_id


def undo_dispatch(db: Session, generation_id: UUID, token: datetime) -> None:
    """A dispatch that put nothing in the queue gives its claim back to the same caller, who
    refuses it or tries again."""
    db.execute(
        update(PostGeneration)
        .where(PostGeneration.id == generation_id, PostGeneration.status == QUEUED)
        .values(status=CLAIMED, claimed_at=token)
    )
    db.commit()


def refuse(db: Session, generation_id: UUID, code: str, *, body: Optional[Mapping[str, Any]] = None,
           token: Optional[datetime] = None) -> bool:
    """A request refused before its turn (uncharged): ``failed`` with ``code``, its key freed
    for a corrected call. False once a turn was queued, it ended or, with ``token``, another
    call took it over. ``body``: the refusal of a request with files, kept for the answer. Commits."""
    values: dict[str, Any] = dict(status=FAILED, refusal_code=code, client_key=None, finished_at=_now())
    if body is not None:
        values["media"] = _with_media(refusal=dict(body))
    done = db.execute(
        update(PostGeneration)
        .where(PostGeneration.id == generation_id, PostGeneration.status == CLAIMED,
               *([PostGeneration.claimed_at == token] if token is not None else ()))
        .values(**values)
        .returning(PostGeneration.id)
    ).scalar()
    db.commit()
    return done is not None


# ── The files of a request ───────────────────────────────────────────────────


def _with_media(**facts: Any):
    given = json.loads(json.dumps(facts, default=str))
    return func.coalesce(PostGeneration.media, text("'{}'::jsonb")).op("||")(literal(given, JSONB))


def hold_media(db: Session, generation_id: UUID, token: datetime) -> bool:
    """The claim of ``token`` waits on its files (``media`` set). False when it is not its own any more. Commits."""
    held = db.execute(
        update(PostGeneration)
        .where(PostGeneration.id == generation_id, PostGeneration.status == CLAIMED,
               PostGeneration.claimed_at == token)
        .values(media=_with_media())
        .returning(PostGeneration.id)
    ).scalar()
    db.commit()
    return held is not None


def renew(db: Session, generation_id: UUID, token: datetime) -> Optional[datetime]:
    """The claim's next token, for the one job that takes it; None when it is not ``token``'s any
    more (a job delivered twice, a claim taken over or ended). Commits."""
    fresh = _now()
    taken = db.execute(
        update(PostGeneration)
        .where(PostGeneration.id == generation_id, PostGeneration.status == CLAIMED,
               PostGeneration.claimed_at == token)
        .values(claimed_at=fresh)
        .returning(PostGeneration.id)
    ).scalar()
    db.commit()
    return fresh if taken is not None else None


def note_stored(db: Session, generation_id: UUID, stored: list[dict[str, Any]]) -> None:
    """What the request's files made so far (our ids), so a refusal or a recovery drops those. Commits."""
    db.execute(update(PostGeneration).where(PostGeneration.id == generation_id)
               .values(media=_with_media(stored=stored)))
    db.commit()


def fetching(db: Session, user_id: UUID, generation_id: UUID) -> int:
    """The user's other requests whose files a worker is still fetching."""
    return (
        db.query(func.count(PostGeneration.id))
        .filter(PostGeneration.user_id == user_id, PostGeneration.id != generation_id,
                PostGeneration.status == CLAIMED, PostGeneration.media.isnot(None),
                PostGeneration.claimed_at > _now() - timedelta(seconds=MEDIA_GRACE_S))
        .scalar() or 0
    )


def lost_media(db: Session, limit: int = 50) -> list[PostGeneration]:
    """The requests with files whose job died before their turn was queued."""
    rows = (
        db.query(PostGeneration)
        .filter(PostGeneration.media.isnot(None), PostGeneration.status.in_((CLAIMED, QUEUED)),
                PostGeneration.claimed_at <= _now() - timedelta(seconds=MEDIA_GRACE_S))
        .order_by(PostGeneration.claimed_at).limit(limit).all()
    )
    return [row for row in rows if stalled(db, row)]


def lose(db: Session, row: PostGeneration) -> bool:
    """A lost claim's end (:func:`lost_media`): ``failed``, uncharged, its key freed. False when a
    retry took it over meanwhile. Commits."""
    done = db.execute(
        update(PostGeneration)
        .where(PostGeneration.id == row.id, PostGeneration.status == row.status,
               PostGeneration.claimed_at == row.claimed_at)
        .values(status=FAILED, refusal_code=NOT_STARTED, client_key=None, finished_at=_now())
        .returning(PostGeneration.id)
    ).scalar()
    db.commit()
    return done is not None


def mark_running(generation_id: Any) -> None:
    """The worker started the turn. Best effort: what it ends as never reads this."""
    from app.database import SessionLocal

    if (parsed := generation_scope.parse(generation_id)) is None:
        return
    db = SessionLocal()
    try:
        db.execute(
            update(PostGeneration)
            .where(PostGeneration.id == parsed, PostGeneration.status.in_((CLAIMED, QUEUED)))
            .values(status=RUNNING, started_at=_now())
        )
        db.commit()
    except Exception:
        db.rollback()
        logger.error("[GENERATION] start not recorded generation=%s", generation_id, exc_info=True)
    finally:
        db.close()


def note_refusal(code: str, cost: Any = None, balance: Any = None) -> None:
    """The first credit refusal the running generation met, on its row (``get_generation``
    answers it; the chat said it only in words): the act's ``cost`` and what was left for it.
    A session of its own. Nothing outside a generation's run; never raises."""
    from app.database import SessionLocal

    generation_id = generation_scope.current()
    if generation_id is None:
        return
    db = SessionLocal()
    try:
        db.execute(
            update(PostGeneration)
            .where(PostGeneration.id == generation_id, PostGeneration.refusal_code.is_(None),
                   PostGeneration.status.in_(POST_GENERATION_OPEN))
            .values(refusal_code=code, refusal={
                "cost": None if cost is None else float(cost), "balance": None if balance is None else float(balance),
            })
        )
        db.commit()
    except Exception:
        db.rollback()
        logger.error("[GENERATION] refusal not recorded generation=%s code=%s", generation_id, code, exc_info=True)
    finally:
        db.close()


# ── The credits ──────────────────────────────────────────────────────────────


def _assistant_counted(now: datetime):
    """The format rows that cost: done, and still reserved (as ``plan_limits`` counts them)."""
    from app.services.plan_limits._core import ASSISTANT_RESERVATION_TTL_SECONDS

    floor = now - timedelta(seconds=ASSISTANT_RESERVATION_TTL_SECONDS)
    return or_(AssistantRequest.status == "success",
               and_(AssistantRequest.status == "pending", AssistantRequest.created_at >= floor))


def _formats(db: Session, generation_id: UUID, *, held: bool) -> Decimal:
    counted = _assistant_counted(_now()) if held else AssistantRequest.status == "success"
    return Decimal(
        db.query(func.coalesce(func.sum(AssistantRequest.credits), 0))
        .filter(AssistantRequest.generation_id == generation_id, counted).scalar() or 0
    )


def _images(db: Session, generation_id: UUID, *, held: bool) -> Decimal:
    from app.services.images.jobs import held_of_generation

    spent = Decimal(
        db.query(func.coalesce(func.sum(ImageGeneration.credits_charged), 0))
        .filter(ImageGeneration.generation_id == generation_id).scalar() or 0
    )
    return spent + (held_of_generation(db, generation_id) if held else Decimal("0"))


def credits(db: Session, row: PostGeneration) -> dict[str, float]:
    """``{text, images, total}`` the generation was charged so far: its turn's row and its
    formats, its images (a late one counts when it finishes)."""
    words = db.query(AgentRequest.credits).filter(AgentRequest.task_id == row.task_id).scalar()
    written = Decimal(words or 0) + _formats(db, row.id, held=False)
    drawn = _images(db, row.id, held=False)
    return {"text": float(written), "images": float(drawn), "total": float(written + drawn)}


def _lock(db: Session, generation_id: UUID) -> None:
    """One reservation of a generation at a time (transaction-scoped). Always taken last: after
    the user's credits or assistant lock where the reservation holds one."""
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('post_generation:' || :id, 0))"),
               {"id": str(generation_id)})


def budget_left(db: Session) -> Optional[float]:
    """What the running generation's ``max_credits`` leaves for its text, its formats and its
    images still to come, less those already spent or held but its turn's own text; None when
    there is no limit (no generation runs here, or it named none). Takes the generation's lock:
    read and reserved in one transaction."""
    generation_id = generation_scope.current()
    if generation_id is None:
        return None
    limit, task_id = (
        db.query(PostGeneration.max_credits, PostGeneration.task_id)
        .filter(PostGeneration.id == generation_id).one_or_none() or (None, None)
    )
    if limit is None:
        return None
    _lock(db, generation_id)
    written = db.query(AgentRequest.credits).filter(AgentRequest.task_id == task_id).scalar()  # its turn already billed
    return float(limit - Decimal(written or 0) - _formats(db, generation_id, held=True)
                 - _images(db, generation_id, held=True))


def text_held(*, message: bool) -> float:
    """What the running turn's text takes from its generation's budget: what it owes and has
    reserved; ``message``: at least the message's own price, which any save will owe (none on a subscription)."""
    from app.services.turn_credits import message_price, owed_by_turn

    owed = owed_by_turn()
    return max(owed, message_price()) if message else owed


def saved(db: Session, generation_id: UUID) -> bool:
    return receipts.exists(db, generation_id)


def is_open(db: Session, generation_id: UUID) -> bool:
    """Whether its run has yet to end."""
    return db.query(PostGeneration.status).filter(
        PostGeneration.id == generation_id).scalar() in POST_GENERATION_OPEN


def over_budget(db: Session, cost: float, *, message: bool) -> Optional[float]:
    """What is left for an act of ``cost`` that the generation's ``max_credits`` does not cover; None
    when it does. ``message``: :func:`text_held`. The refuser notes it (:func:`note_refusal`)."""
    left = budget_left(db)
    if left is None:
        return None
    spendable = left - text_held(message=message or saved(db, generation_scope.current()))
    if cost <= spendable + 1e-9:
        return None
    return max(0.0, spendable)


def require_message_room(db: Session) -> None:
    """A save that reserved nothing (a ready text saved as it is) still owes the message: refused
    before it is written when ``max_credits`` does not cover that. A format's save owes
    its own reservation instead."""
    generation_id = generation_scope.current()
    if generation_id is None:
        return
    from app.services.turn_credits import message_price, owed_by_turn

    if owed_by_turn() or receipts.exists(db, generation_id):
        return
    if db.query(AssistantRequest.id).filter(
        AssistantRequest.generation_id == generation_id, AssistantRequest.kind == "post_assistant",
        AssistantRequest.status.in_(("pending", "success")),
    ).first() is not None:
        return
    price = message_price()  # none on a local subscription
    left = None if not price else budget_left(db)
    if left is None or price <= left + 1e-9:
        return
    from app.services.coded_http_error import CodedHTTPException

    # The caller's transaction is its own to end (it may be a savepoint).
    note_refusal(BUDGET_EXCEEDED, price, max(0.0, left))
    raise CodedHTTPException(409, "This request's credit limit doesn't cover it, so nothing was saved.",
                             code=BUDGET_EXCEEDED)


# ── The end ──────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class TextBill:
    """What a generation's turn is billed (``turn_finish.bill_turn``)."""

    status: str
    parts: dict[str, Any]
    network_versions: int


def for_task(db: Session, task_id: str) -> Optional[PostGeneration]:
    return db.execute(select(PostGeneration).where(PostGeneration.task_id == task_id)).scalar_one_or_none()


def text_bill(db: Session, row: PostGeneration, *, merged: bool, status: str, parts: Optional[Mapping[str, Any]],
              network_versions: int) -> TextBill:
    """The predicate (module docstring): what ``status`` and ``parts`` become once the receipts
    are read. ``merged``: the turn's own end, with its own parts."""
    # Not billed: priced parts and versions go, what ran on a local subscription stays on its row at 0.
    kept = {SUBSCRIPTION_PART: (parts or {})[SUBSCRIPTION_PART]} if (parts or {}).get(SUBSCRIPTION_PART) else {}
    if not receipts.exists(db, row.id):
        return TextBill("noop" if status == "success" else status, kept, 0)
    if merged:
        return TextBill(status, dict(parts or {}), network_versions)
    done = receipts.done(db, row.id)
    from app.services.turn_subscription import with_call_history

    return TextBill("success", with_call_history(done.parts, parts), done.versions) if done.billed else TextBill("noop", kept, 0)


def _worked(db: Session, generation_id: UUID) -> bool:
    """Whether the run holds a format written or an image drawn or being drawn, saved or not."""
    return db.query(AssistantRequest.id).filter(
        AssistantRequest.generation_id == generation_id, AssistantRequest.status.in_(("pending", "success")),
    ).first() is not None or db.query(ImageGeneration.id).filter(
        ImageGeneration.generation_id == generation_id, ImageGeneration.status != "failed").first() is not None


def finish(db: Session, row: PostGeneration, *, merged: bool, acted: bool = False) -> str:
    """The generation's end, once its turn's row is there: its open formats settled, its status
    written. The first end wins. ``acted``: the turn finished a priced act, saved or not.
    Commits; returns the status it holds."""
    kept = receipts.exists(db, row.id)
    nothing = merged and not (kept or acted or _worked(db, row.id))
    open_rows = db.query(AssistantRequest).filter(
        AssistantRequest.generation_id == row.id, AssistantRequest.status == "pending")
    if kept:
        # A video still being read is its worker's to settle: paid for only once it is read (``videos.notes``).
        open_rows = open_rows.filter(or_(AssistantRequest.kind == "post_assistant", exists().where(
            MediaVideoNote.claim_id == AssistantRequest.id, MediaVideoNote.status == "ready")))
    open_rows.update({"status": "success" if kept else "failed"}, synchronize_session=False)
    refused = func.coalesce(PostGeneration.refusal_code, "") != ""
    if merged:
        ended = (PARTIAL, SUCCEEDED) if kept else (FAILED, NEEDS_INPUT)
        status: Any = case((refused, ended[0]), else_=ended[1])
    else:
        status = PARTIAL if kept else FAILED
    values: dict[str, Any] = {"status": status, "finished_at": _now()}
    if nothing:
        values.update(client_key=case((refused, None), else_=PostGeneration.client_key),
                      session_id=case((refused, None), else_=PostGeneration.session_id))
    db.execute(
        update(PostGeneration)
        .where(PostGeneration.id == row.id, PostGeneration.status.in_(POST_GENERATION_OPEN))
        .values(**values)
    )
    db.commit()
    db.refresh(row)
    return row.status


def undone(row: PostGeneration) -> bool:
    """Whether its turn ended as a refused request: refused for credits before it did anything."""
    return row.status == FAILED and row.session_id is None and row.refusal is not None


def drafts_of(db: Session, generation_id: UUID) -> list[dict[str, Any]]:
    """The posts the generation saved, in the order it first wrote each: ``{post_id, kind}``
    (``created`` beats ``updated``). A draft deleted since is not there."""
    return receipts.posts(db, generation_id)


__all__ = [
    "BUDGET_EXCEEDED", "CLAIM_GRACE_S", "CREDIT_LIMIT", "Claim", "IDEMPOTENCY_CONFLICT", "IdempotencyConflict",
    "MEDIA_GRACE_S", "NotDispatchable", "TextBill", "begin_dispatch", "budget_left", "claim",
    "credits", "drafts_of", "fetching", "finish", "for_task", "hold_media", "is_open", "lose", "lost_media",
    "mark_running", "note_refusal", "note_stored", "over_budget", "payload_hash", "refuse", "renew",
    "require_message_room", "saved", "stalled", "text_bill", "text_held", "turn_exists",
    "undo_dispatch", "undone",
]
