"""The post assistant's credit: one ``assistant_requests`` row per served request.

Every caller that charges a post-assistant price — the in-modal assistant
(``assistant_edit``), the chat's Format button, MCP and API v1 format — reserves
before its model call and settles after, so one request is exactly one row:

- :func:`reserve` — the per-user advisory lock, ``check_credit_limit`` at the price (raises
  ``CreditShortfall``, a 429) and a committed ``pending`` row; returns its id.
- :func:`settle` — the row's terminal status on the request (async; the failures,
  the free answers): ``success`` keeps the credit spent, ``failed`` releases it,
  :data:`FREE_STATUS` costs nothing.
- :func:`settle_sync` — the same from a worker thread with its own session (a
  FastAPI background task after the response, a Celery task).
- :func:`reserve_cancel_safe` — :func:`reserve` for an async caller a Stop can cancel.

A terminal status is written only over ``pending`` (:func:`finish`): the first one wins.

A reservation never settled (the process killed mid-flight) ages out of the count
after ``ASSISTANT_RESERVATION_TTL_SECONDS``.
"""

import logging
import uuid
from typing import Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models.assistant_request import AssistantRequest
from app.models.user import User
from app.plans import CREDIT_COST_POST_ASSISTANT, get_plan
from app.services import generation_scope, plan_limits, post_generations
from app.services.loop_safe_locks import run_off_loop as off_loop
from app.services import turn_credits
from app.services.post_format import MODEL
from app.services.turn_credits import CREDIT_LIMIT

logger = logging.getLogger("app.api.routes.assistant")

#: A reservation the server answered without a model call (or with no edit): counted
#: neither as spent (``success``) nor as in flight (``pending``), so it costs no credit.
FREE_STATUS = "free"
#: The refusal's ``reason`` (``CreditShortfall``): the web words the assistant's wall by it.
REASON = "post_assistant"
#: A video read's rows (``AssistantRequest.kind``; ``videos.notes``) and its shortfall's reason.
VIDEO_READ = "video_read"


def reserve(
    db: Session, user: User, *, model: str = MODEL, kind: str = REASON, cost: float = CREDIT_COST_POST_ASSISTANT,
    beside: float = 0.0, reservation_id: Optional[uuid.UUID] = None,
) -> uuid.UUID:
    """Serialise the credit gate for one user and claim the credit up front.

    ``check_credit_limit`` read usage and the meter row was only
    written *after* the LLM round-trip, with nothing in between holding a lock —
    so N concurrent edits all passed the gate on the same stale count and each
    could still fire up to three OpenRouter calls. The soft ceiling documented on
    ``check_credit_limit`` ("the request that crosses the line may push slightly
    over") is sound for one request; it is what fails for N.

    The lock is the same per-user ``pg_advisory_xact_lock`` other credit writers
    take, and like theirs, it is transaction-scoped: the commit below releases it. It
    deliberately does NOT span the LLM call — a transaction parked on three
    8192-token completions would hold a pool connection per concurrent request and
    turn a per-user race into a database-wide outage. What carries the
    serialisation past the lock is the committed ``pending`` row:
    ``count_assistant_this_period`` counts live reservations, so the next request
    through the gate reads this claim rather than a stale count.

    ``kind`` and ``cost``: another act charged the same way (:data:`VIDEO_READ`). ``beside``: credits the balance
    must cover with it and nothing holds yet (the chat message it runs in, ``turn_credits.unpriced_base``).
    ``reservation_id``: the row's id, named by a caller that keeps it (a video's claim).

    Blocking: an async caller runs it off the loop (``run_off_loop``). Returns the
    reservation id, which the caller MUST settle (:func:`settle` / :func:`settle_sync`).
    """
    from app.services.llm import local_ai

    if kind == REASON and (sub := local_ai.price_provider("post_assistant")):
        # On a local subscription its model call costs nothing: a free row naming it, no gate (``local_ai``).
        if sub not in local_ai.SLUGS:  # a provider with no chat cannot answer an edit: refused, never charged
            raise local_ai.SubscriptionError(sub, "bad_request", detail="this subscription has no chat")
        reservation_id = uuid.uuid4()
        db.add(AssistantRequest(id=reservation_id, user_id=user.id, status="pending", model=local_ai.SLUGS[sub],
                                credits=0, generation_id=generation_scope.current()))
        db.commit()
        logger.info("[CREDITS] subscription=%s post_assistant request=%s credits=0", sub, reservation_id)
        return reservation_id
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended('assistant_credit:' || :uid, 0))"),
        {"uid": str(user.id)},
    )
    # Raises LimitExceeded (429) when out of credits. Now under the lock, so
    # the count it reads already includes every in-flight edit for this user.
    try:
        # The balance, less what a chat turn running here already owes, covers the price whole: a
        # request let in on less took the ledger below zero.
        plan_limits.check_credit_limit(db, user, cost=cost + beside, reason=kind)
        _check_budget(db, user, cost, message=kind != REASON)
    except Exception as exc:
        # Nothing written yet; release the xact lock before raising (see db_locks.py).
        db.rollback()
        if (code := getattr(exc, "code", None)) in (CREDIT_LIMIT, post_generations.BUDGET_EXCEEDED):
            post_generations.note_refusal(code, getattr(exc, "cost", None), getattr(exc, "balance", None))
        raise
    reservation_id = reservation_id or uuid.uuid4()
    db.add(AssistantRequest(id=reservation_id, user_id=user.id, status="pending", model=model, kind=kind,
                            credits=cost, generation_id=generation_scope.current()))
    db.commit()
    return reservation_id


def _check_budget(db: Session, user: User, cost: float, *, message: bool = False) -> None:
    """A format (a video read) inside a generation's run holds its price in that generation's ``max_credits`` too.
    ``message``: the turn's message is paid beside it (a format is paid instead of it)."""
    left = post_generations.over_budget(db, float(cost), message=message)
    if left is not None:
        turn_credits.refused_by_budget()
        raise plan_limits.BudgetExceeded(
            balance=left, cost=cost, plan=get_plan(user.plan).slug)


def _of_generation(db: Session, reservation_id: uuid.UUID, status: str) -> str:
    """``status`` as this reservation's generation lets it be written now: a generation's format is
    charged only when that run saved a post. Its run still open with nothing
    saved yet keeps the row ``pending`` — the run's end settles it (``post_generations.finish``)."""
    if status != "success":
        return status
    generation_id = db.query(AssistantRequest.generation_id).filter(AssistantRequest.id == reservation_id).scalar()
    if generation_id is None or post_generations.saved(db, generation_id):
        return status
    return "pending" if post_generations.is_open(db, generation_id) else FREE_STATUS


def finish(
    db: Session, reservation_id: uuid.UUID, status: str, error_message: Optional[str] = None,
) -> Optional[str]:
    """The reservation's terminal status, written only while it is still ``pending`` and
    committed: the first terminal status wins, so a late ``success`` never reverses a
    ``failed`` (a Stop's release) nor a ``failed`` a ``success``. Returns the status the row
    holds after the write (``status`` when this one won, the earlier one when it lost), None
    when the row is gone or the write failed. Never raises."""
    try:
        status = _of_generation(db, reservation_id, status)
        updated = (
            db.query(AssistantRequest)
            .filter(AssistantRequest.id == reservation_id, AssistantRequest.status == "pending")
            .update({"status": status, "error_message": error_message}, synchronize_session=False)
        )
        db.commit()
        if updated:
            return status
        held = db.query(AssistantRequest.status).filter(AssistantRequest.id == reservation_id).scalar()
        if held is None:
            logger.error(
                "Post-assistant reservation %s vanished before it could be finalised as %s",
                reservation_id,
                status,
            )
        else:
            logger.info("Post-assistant reservation %s already %s: %s not written", reservation_id, held, status)
        return held
    except Exception as e:
        db.rollback()
        logger.error(f"Failed to finalise assistant request {reservation_id}: {e}", exc_info=True)
        return None


def stage_status(db: Session, reservation_id: uuid.UUID, status: str) -> bool:
    """The reservation's terminal status in the caller's open transaction, over ``pending``
    only (as :func:`finish`), committed with what it pays for (a formatted draft's write,
    ``format_post._write``): a process killed after that commit has already settled it.
    True when the row holds ``status`` now (written here, or already: one turn's bill pays
    for each draft it formats); False when another status won (a Stop released it), and
    the caller rolls back what it would have paid for. Inside a generation's run the row may stay
    ``pending`` for that run's end (:func:`_of_generation`): True then too."""
    status = _of_generation(db, reservation_id, status)
    written = db.query(AssistantRequest).filter(
        AssistantRequest.id == reservation_id, AssistantRequest.status == "pending",
    ).update({"status": status}, synchronize_session=False)
    if written:
        return True
    held = db.query(AssistantRequest.status).filter(AssistantRequest.id == reservation_id).scalar()
    return held == status


def mark(
    db: Session, reservation_id: uuid.UUID, status: str, error_message: Optional[str] = None,
) -> bool:
    """:func:`finish`, True when the write ran (won or lost to an earlier terminal status). Never raises."""
    return finish(db, reservation_id, status, error_message) is not None


async def settle(
    db: Session,
    reservation_id: uuid.UUID,
    *,
    user: User,
    status: str,
    error_message: Optional[str] = None,
) -> None:
    """Settle a reservation to its terminal status on the request. Never raises.

    The inline path, for the failures (a 502 or a cancelled request drops
    background tasks) and the free answers; a success can settle after the
    response (:func:`settle_sync`).

    The extra-credit ledger is settled on every terminal branch, not just
    success. A ``pending`` row counts towards credit usage, so a reservation that
    pushed the user past the plan cap may already have been charged to extras by
    some other request's settlement; only settling again once this row leaves the
    count is what hands that back.
    """
    # The status write stays on the loop: under a cancelled request an awaited
    # thread hop may never run, and this write is what releases the credit.
    if not mark(db, reservation_id, status, error_message):
        return
    # Off the loop: settlement waits on the ai_credits lock (see db_locks.py).
    await off_loop(plan_limits.settle_extra_credits, db, user)


def settle_sync(
    reservation_id: uuid.UUID, user_id: uuid.UUID, status: str = "success",
    error_message: Optional[str] = None,
) -> Optional[str]:
    """:func:`settle` from a worker thread, in its own session (the request's is
    closed by then). Until this commits, the committed ``pending`` row already counts
    the credit, so the gate stays correct for the next request. Returns the status that
    won (:func:`finish`). Never raises."""
    db = SessionLocal()
    try:
        held = finish(db, reservation_id, status, error_message)
        if held is not None:
            # Never raises; takes the ai_credits lock on this worker thread.
            plan_limits.settle_extra_credits_for_user_id(db, user_id)
        return held
    finally:
        db.close()


async def reserve_cancel_safe(user_id: uuid.UUID, *, model: str = MODEL) -> uuid.UUID:
    """:func:`reserve` off the loop, in its own session, safe to cancel: a caller cancelled
    while the thread waits on the advisory lock (a Stop) never leaves a ``pending`` row
    nobody settles — the reservation the thread made is released (``failed``) by whichever
    side sees the cancel last. Raises ``LimitExceeded`` as :func:`reserve` does, ``LookupError``
    when the user is gone."""
    import asyncio
    import threading

    from app.services.llm import local_ai

    await local_ai.resolve_engine()
    lock = threading.Lock()
    handoff: dict = {"abandoned": False, "id": None}

    def run() -> uuid.UUID:
        db = SessionLocal()
        try:
            user = db.get(User, user_id)
            if user is None:
                raise LookupError(f"user {user_id} is gone")
            reservation_id = reserve(db, user, model=model)
        finally:
            db.close()
        with lock:
            handoff["id"] = reservation_id
            abandoned = handoff["abandoned"]
        if abandoned:
            settle_sync(reservation_id, user_id, "failed", "cancelled before the request started")
        return reservation_id

    try:
        return await asyncio.to_thread(run)
    except asyncio.CancelledError:
        with lock:
            handoff["abandoned"] = True
            made = handoff["id"]
        if made is not None:
            # The thread finished before the cancel landed: release its reservation here.
            # Handed to a thread at once, never awaited: under a cancel an awaited thread hop may
            # never run, and the loop may be the turn worker's, shared.
            from app.services.loop_safe_locks import run_soon_off_loop

            run_soon_off_loop(settle_sync, made, user_id, "failed", "cancelled before the request started")
        raise
