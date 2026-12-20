"""What ``generate_post`` and ``get_generation`` DO: the run half of ``mcp/tools_generation.py``.

A generation is one chat turn (agent v2, the Home chat's own path and prices) whose message is the
caller's ``request`` as sent: ``sessions.create.create_chat_session``, then ``sessions.chat.dispatch_turn``
with its claim and its :class:`~app.agents.generation_turn.GenerationInput`. Nothing here writes a post or a
charge: the turn's placement saves its drafts with the app's provenance, its record, receipts and bill are
``services/post_generations``.

**The order** (:func:`generate`): the caller's gate, the claim (``post_generations.claim``: a replay answers its
row, whatever was renamed or deleted since), then every check that may refuse (:func:`_prepare`), the chat, the
dispatch. A refusal on the way frees the key and removes the chat this call made, so nothing is written or
charged (:func:`_refused`). A call that died in between is taken over by a retry with its key; its chat has the
generation's own id, so a retry finds it. A request with files (``media``, ``files``) is checked the same way, then
handed to a worker's job that stores them and starts its turn (``mcp/generation_media``).

**A chat each**, ``reply_to`` apart: that runs in its parent's chat, when the parent is the chat's last
generation and has ended (:func:`_parent_chat`).

**The answer** (:func:`answer`) is read from the row, its receipts and the turn's own facts
(``generation_turn.answer_facts``), never from what the chat holds now.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from typing import Any, Optional, Sequence
from uuid import UUID

import anyio.to_thread

from app.mcp import generation_media, model_defaults
from app.mcp.errors import McpFailure
from app.edition_text import sold
from app.models.post_generation import (
    CLAIMED, FAILED, NEEDS_INPUT, NOT_STARTED, POST_GENERATION_ENDED, SUCCEEDED, PARTIAL, PostGeneration,
)

logger = logging.getLogger(__name__)

#: How long ``generate_post`` waits on its turn before it answers ``queued`` or ``running``.
WAIT_S = 20
#: ``get_generation``'s longest and default ``wait_s``.
READ_WAIT_MAX = 20
READ_WAIT_DEFAULT = 15
#: How often a wait re-reads the row.
RECHECK_S = 0.5
#: How long a ``reply_to`` leaves its parent's turn to release the chat's slot (it ends just before that).
SLOT_WAIT_MS = 2500
#: What a claim whose process died answers (``post_generations.stalled``).
NOT_STARTED_NOTE = f"It never started{sold('; nothing was charged')}. Send the request again."

SAVED_NOTE = (
    "Saved as shown. update_draft changes the text; schedule_draft schedules or queues a draft."
)
OPEN_NOTE = "Postory is still writing; call get_generation with this generation_id. Nothing runs or is charged twice."
QUESTION_NOTE = (
    "No draft was saved and no text was charged: `message` is Postory's reply. Answer it with generate_post, "
    "`reply_to` this generation_id."
)
FAILED_NOTE = "No draft was saved and no text was charged."


# --------------------------------------------------------------------------- #
# Before the run
# --------------------------------------------------------------------------- #
@dataclass
class _Run:
    """What the checks give the start."""

    row: PostGeneration
    token: datetime
    session_id: str
    #: A chat this run makes (no ``reply_to``).
    new_chat: bool
    #: The chat's accounts: a new chat's, or those a ``reply_to`` names. None: left as they are.
    account_ids: Optional[list[str]] = None
    fields: dict[str, Any] = field(default_factory=dict)
    skill_ids: list[UUID] = field(default_factory=list)
    #: The request's files, as chat attachments.
    attachment_ids: list[UUID] = field(default_factory=list)
    #: Its documents, as chat documents.
    document_ids: list[UUID] = field(default_factory=list)
    #: The models the request named that became the user's own (``model_defaults.keep``'s answer).
    new_defaults: dict[str, Any] = field(default_factory=dict)


def _session():
    from app.database import SessionLocal

    return SessionLocal()


def _payload(params: dict) -> dict:
    """What an idempotency key stands for: the request as validated, without the key; an AI app's file by its
    id, never its signed link. Hashed only: the row keeps :func:`_snapshot`."""
    from app.mcp.generation_media import payload_files

    given = {**params, "files": payload_files(params.get("files"))}
    return {k: v for k, v in given.items() if k != "idempotency_key" and v not in (None, [])}


def _snapshot(payload: dict) -> dict:
    """The request as its row keeps it: :func:`_payload` with no media link whole."""
    from app.mcp.generation_media import payload_media

    if payload.get("documents"):
        payload = {**payload, "documents": payload_media(payload["documents"])}
    return {**payload, "media": payload_media(payload["media"])} if payload.get("media") else payload


def _claim(caller, params: dict):
    """The caller's gate, then the request's row (``post_generations.Claim``). ``not_found`` for another
    user's ``reply_to`` (before any row)."""
    from app.mcp.gates import require_writer
    from app.services import post_generations
    from app.services.skills import ensure_seeded

    db = _session()
    try:
        user = require_writer(db, caller)
        ensure_seeded(db, user.id)  # it commits: before the run's rows are read
        key = params.get("idempotency_key")
        parent = _owned(db, caller, params["reply_to"]) if params.get("reply_to") else None
        payload = _payload(params)
        try:
            claim = post_generations.claim(
                db, user.id, created_via=caller.created_via, grant_id=caller.grant_id,
                client_key=str(key) if key else None, payload=payload, snapshot=_snapshot(payload),
                max_credits=params.get("max_credits"), parent_id=parent.id if parent is not None else None,
            )
        except post_generations.IdempotencyConflict as exc:
            raise McpFailure(
                "This idempotency_key already names another request; use a new key for this one.",
                code="idempotency_conflict",
            ) from exc
        return claim
    finally:
        db.close()


def _prepare(caller, params: dict, row: PostGeneration, token: datetime, attachment_ids: Sequence[UUID] = (),
             document_ids: Sequence[UUID] = ()) -> _Run:
    """Everything that may refuse the run before its chat exists (contract: refused, uncharged).
    ``attachment_ids``, ``document_ids``: the request's files and documents, once stored."""
    from app.database import SessionLocal
    from app.mcp.gates import require_writer

    db = SessionLocal()
    try:
        user = require_writer(db, caller)
        if params.get("reply_to"):
            run = _Run(row, token, _parent_chat(db, _owned(db, caller, params["reply_to"])), new_chat=False)
        else:
            run = _Run(row, token, str(row.id), new_chat=True)
        run.attachment_ids = list(attachment_ids)
        run.document_ids = list(document_ids)
        _read_fields(db, caller, user, params, run)
        _require_room(db, user, params, run)
        return run
    finally:
        db.close()


def _owned(db, caller, generation_id: UUID) -> PostGeneration:
    row = (
        db.query(PostGeneration)
        .filter(PostGeneration.id == generation_id, PostGeneration.user_id == caller.user_id).one_or_none()
    )
    if row is None:
        raise McpFailure("No generation of this user has that id.", code="not_found")
    return row


def _parent_chat(db, parent: PostGeneration) -> str:
    """The chat a ``reply_to`` runs in. A row that never ran (refused after its dispatch was undone) is no
    generation of the chat."""
    from sqlalchemy import and_, not_

    if parent.status not in POST_GENERATION_ENDED:
        raise McpFailure(
            "That generation is still running; reply to it once its status says it ended.", code="already_running",
        )
    later = parent.session_id and (
        db.query(PostGeneration.id)
        .filter(
            PostGeneration.session_id == parent.session_id, PostGeneration.id != parent.id,
            PostGeneration.claimed_at > parent.claimed_at,
            not_(and_(PostGeneration.status.in_((CLAIMED, FAILED)), PostGeneration.started_at.is_(None))),
        )
        .order_by(PostGeneration.claimed_at.desc()).first()
    )
    if later:
        raise McpFailure(
            "That generation was already replied to; reply to the latest one of its chat (`latest_generation_id`).",
            code="conflict", latest_generation_id=str(later[0]),
        )
    if not parent.session_id:
        raise McpFailure("That generation never started, so it cannot be replied to.", code="conflict")
    return parent.session_id


def _read_fields(db, caller, user, params: dict, run: _Run) -> None:
    """The caller's fields, each a value Postory offers, as the turn takes them (``generation_turn``)."""
    from app.mcp import generation_options as options
    from app.mcp.draft_accounts import resolve_targets
    from app.services import model_choice

    fields = run.fields
    catalogue = options.catalogue(db) if any(params.get(k) for k in ("model", "post_type", "language")) else {}
    if params.get("model"):
        fields["model"] = options.pick(catalogue["models"], params["model"], "model")["slug"]
    if params.get("post_type"):
        fields["post_type"] = options.pick(catalogue["post_types"], params["post_type"], "post_type")["slug"]
    if params.get("language"):
        fields["language"] = options.pick(catalogue["languages"], params["language"], "language")
    for key in ("max_chars", "count", "web_search"):
        if params.get(key) is not None:
            fields[key] = params[key]
    if params.get("image") is not None:
        fields["image"] = options.checked_image(params["image"], model_choice.image(user.agent_preferences)) or {}
    if params.get("skills"):
        run.skill_ids = list(dict.fromkeys(_skill(db, user.id, ref).id for ref in params["skills"]))
        fields["skills"] = [str(i) for i in run.skill_ids]

    wanted = params.get("connection_ids")
    if wanted:
        fields["connection_ids"] = [str(i) for i in wanted]
    if wanted or run.new_chat:
        targets = resolve_targets(db, caller, wanted)
        _require_active(db, user, targets)
        run.account_ids = [str(t.id) for t in targets]
    _require_turn_fits(db, user, params["request"], run)


def _skill(db, user_id, ref: str):
    """The user's skill ``ref`` names: its id or slug, else its whole name (``skill_ops.find``'s refusals:
    unknown, off, or of a kind no post takes)."""
    from app.mcp import skill_ops
    from app.services.skills import get_user_skill, list_user_skills

    if get_user_skill(db, user_id, ref.strip()) is None:
        named = [s for s in list_user_skills(db, user_id) if s.name.strip().casefold() == ref.strip().casefold()]
        if len(named) == 1:
            ref = str(named[0].id)
    return skill_ops.find(db, user_id, ref, skill_ops.IMAGE_KINDS)


def _require_turn_fits(db, user, request: str, run: _Run) -> None:
    """The dispatch's own refusals, before a chat is made: a request its elements grow past the
    chat's limit (``element_message_too_long``), more of their images than one message takes
    (``element_too_many_photos``), skills past the cap (``skill_limit_reached``)."""
    from app.services.element_text import expand_message
    from app.services.chat_attachments import element_photos
    from app.services.chat_attachments.registry import BY_MESSAGE
    from app.services.sessions.turn_skills import overflow_words, room_overflow

    named = expand_message(db, user.id, request)
    element_photos.plan(db, user.id, None, None, element_photos.once(element_photos.named_in(named.items, BY_MESSAGE)),
                      run.attachment_ids)
    overflow = room_overflow(db, user.id, [*run.skill_ids, *named.skill_ids])
    if overflow is not None:
        raise McpFailure(
            overflow_words(overflow, "request") + " Nothing was written.", code="skill_limit_reached", **overflow,
        )


def _require_active(db, user, targets) -> None:
    """Refuse a run for an account the plan suspended (over the account cap): the coded
    ``connection_suspended`` the queue, publish and ``POST /api/sessions`` raise."""
    from app.services.plan_limits import LimitExceeded, require_connection_active

    for target in targets:
        try:
            require_connection_active(db, user, target.id)
        except LimitExceeded as exc:
            from app.mcp.errors import error_body

            raise McpFailure(error_body(exc)["message"], code="connection_suspended") from exc


def _require_room(db, user, params: dict, run: _Run) -> None:
    """A free chat slot and, for a new chat, the account's chat cap (the web's New chat checks the same)."""
    from app.api.routes.sessions import MAX_SESSIONS_PER_USER
    from app.services import post_generations
    from app.services.adk_session import count_user_sessions
    from app.services.task_redis import CHAT_MAX_CONCURRENT, get_user_active_sessions

    active = {str(s) for s in get_user_active_sessions(str(user.id))} - {run.session_id}
    if len(active) + post_generations.fetching(db, user.id, run.row.id) >= CHAT_MAX_CONCURRENT:
        raise _busy()
    if run.new_chat and count_user_sessions(db, user.id) >= MAX_SESSIONS_PER_USER:
        raise McpFailure(
            f"This Postory account has the most chats it may keep ({MAX_SESSIONS_PER_USER}). "
            "Deleting old chats makes room; nothing was written.",
            code="conflict",
        )


def _busy() -> McpFailure:
    return McpFailure(
        "Postory is already writing in this account's chats. Try again in a minute.", code="already_running",
    )


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #
async def generate(caller, params: dict) -> dict:
    """One ``generate_post`` call (module docstring)."""
    claim = await anyio.to_thread.run_sync(_claim, caller, params)
    if not claim.owned:
        return await read(caller, claim.generation.id, WAIT_S, replayed=True)
    generation_id = claim.generation.id
    items = generation_media.items_of(params)
    made: list[str] = []
    try:
        run = await anyio.to_thread.run_sync(_prepare, caller, params, claim.generation, claim.token)
        if items:
            await anyio.to_thread.run_sync(generation_media.launch, caller, claim, items)
        else:
            started = await _start(caller, params, claim, run, made)
    except Exception as exc:
        await _refused(caller, claim.generation, exc, made)
        raise
    if items:
        return await _read_with_files(caller, generation_id)
    if started:
        logger.info("[GENERATION] started generation=%s accounts=%s", generation_id, len(run.account_ids or ()))
    body = await read(caller, generation_id, WAIT_S, replayed=not started)
    if started and body["status"] == FAILED:
        await anyio.to_thread.run_sync(_raise_undone, caller, generation_id)
    return {**body, **run.new_defaults}


def _raise_undone(caller, generation_id: UUID) -> None:
    """Raise the credit refusal the run met before it did anything, inside the call's own wait
    (``post_generations.undone``): as every other refusal, the key is free and no chat is left."""
    from app.services import post_generations

    db = _session()
    try:
        row = _owned(db, caller, generation_id)
        if post_generations.undone(row):
            body = {"message": FAILED_NOTE, **_short(row)}
            raise McpFailure(body.pop("message"), code=row.refusal_code, generation_id=str(row.id), **body)
    finally:
        db.close()


def _short(row: PostGeneration) -> dict[str, Any]:
    """A credit refusal in words and numbers: what the act needs and what is left for it, of the request's
    own ``max_credits`` (``credits_allowed``) or of the balance (``credits_available``)."""
    from app.services import post_generations
    from app.services.turn_credits import budget_line, needs_line

    cost, balance = (row.refusal or {}).get("cost"), (row.refusal or {}).get("balance")
    if cost is None or balance is None:
        return {}
    budget = row.refusal_code == post_generations.BUDGET_EXCEEDED
    return {
        "message": budget_line(cost, balance) if budget else needs_line(cost, balance),
        "credits_needed": cost, "credits_allowed" if budget else "credits_available": balance,
    }


async def _read_with_files(caller, generation_id: UUID) -> dict:
    """The answer of a request whose files a worker stores; a refusal inside the wait is raised, as the call's own."""
    body = await read(caller, generation_id, WAIT_S)
    if body["status"] == FAILED:
        await anyio.to_thread.run_sync(generation_media.raised, caller, generation_id)
        await anyio.to_thread.run_sync(_raise_undone, caller, generation_id)
    return body


async def _start(caller, params: dict, claim, run: _Run, made: list[str]) -> bool:
    """The chat and its turn. False when another call with the key dispatched it first. ``made``: the chat
    this call made, for :func:`_refused`."""
    from app.agents.generation_turn import GenerationInput
    from app.models.user import User
    from app.schemas.session import CreateSessionRequest, ModelOption, SendMessageRequest
    from app.services import model_choice
    from app.services.adk_session import get_session
    from app.services.post_generations import NotDispatchable
    from app.services.sessions.chat import dispatch_turn
    from app.services.sessions.create import create_chat_session
    from app.services.sessions.errors import ChatAlreadyGenerating, ChatLimitReached, EditSaveInProgress
    from app.services.sessions.tasks import wait_task_status

    db = _session()
    try:
        user = db.get(User, caller.user_id)
        if not run.new_chat:
            # The parent's end is written just before its turn lets go of the chat.
            await wait_task_status(user.id, run.session_id, SLOT_WAIT_MS)
        session = await get_session(user.id, run.session_id, with_events=False)
        if session is None and not run.new_chat:
            raise McpFailure("That generation's chat was deleted, so it cannot be replied to.", code="not_found")
        if session is None:
            made.append(run.session_id)
            await create_chat_session(
                db, user,
                CreateSessionRequest(
                    message=params["request"], studio_source="agent",
                    social_connection_ids=[UUID(i) for i in run.account_ids or []],
                ),
                session_id=run.session_id, extra_state=_chat_state(caller),
            )
            session = await get_session(user.id, run.session_id, with_events=False)
        sent: dict[str, Any] = {"message": params["request"]}
        # The model the user chose as theirs writes what names none, in an older chat too.
        if not run.fields.get("model") and (mine := model_choice.text_option(db, user.agent_preferences)):
            sent["model"] = ModelOption(**mine)
        if run.skill_ids:
            sent["skill_ids"] = run.skill_ids
        if run.attachment_ids:
            sent["attachment_ids"] = run.attachment_ids
        if run.document_ids:
            sent["document_ids"] = run.document_ids
        if not run.new_chat and run.account_ids:
            sent["social_connection_ids"] = [UUID(i) for i in run.account_ids]
        try:
            await dispatch_turn(
                db, user, run.session_id, session, SendMessageRequest(**sent), mcp_run=True, claim=claim,
                generation_input=GenerationInput(
                    sources=params.get("sources") or (), fields=run.fields, may_schedule=may_schedule(caller),
                    no_ai_images=bool(caller.claude_host),
                ),
            )
        except NotDispatchable:
            return False
        except (ChatLimitReached, ChatAlreadyGenerating, EditSaveInProgress) as exc:
            raise _busy() from exc
        db.commit()
    finally:
        db.close()
    if not params.get("model_once") and caller.created_via != "api":
        run.new_defaults = await anyio.to_thread.run_sync(partial(
            model_defaults.keep, caller.user_id, text=run.fields.get("model"),
            image=(run.fields.get("image") or {}).get("model"),
        ))
    return True


def _chat_state(caller) -> dict[str, Any]:
    """A new chat's server-written keys, never a client field: the saves' provenance, and that every post
    the turn writes is saved as a draft (``services/studio_placement``)."""
    from app.services.studio_placement import MCP_ORIGIN, MCP_PROVENANCE_KEY, PLACEMENT_DEFAULT_KEY, STUDIO_ORIGIN_KEY

    return {
        STUDIO_ORIGIN_KEY: MCP_ORIGIN,
        PLACEMENT_DEFAULT_KEY: {"kind": "drafts", "per_day": 1},
        MCP_PROVENANCE_KEY: {
            "created_via": caller.created_via, "grant_id": str(caller.grant_id) if caller.grant_id else None,
        },
    }


def may_schedule(caller) -> bool:
    """Whether the request's words may schedule its own new posts: the publish scope, while AI-app
    publishing is on (``gates.require_publisher``)."""
    from app.config import settings
    from app.mcp.registry import SCOPE_PUBLISH, required_for

    return settings.mcp_publish_enabled and all(scope in caller.scopes for scope in required_for(SCOPE_PUBLISH))


async def _refused(caller, row: PostGeneration, exc: Exception, made: list[str]) -> None:
    """A run stopped before its turn was queued: its row ends, its key is freed and the chat this call made
    goes. A turn that may be in the queue (an error after its enqueue) is left to run."""
    from app.mcp.errors import error_body
    from app.services.adk_session import delete_session

    code = str(error_body(exc).get("code") or "internal_error")[:64]
    if await anyio.to_thread.run_sync(_free_claim, row, code):
        for session_id in made:
            await delete_session(caller.user_id, session_id)


def _free_claim(row: PostGeneration, code: str) -> bool:
    from app.services import post_generations

    db = _session()
    try:
        return not post_generations.turn_exists(db, row) and post_generations.refuse(db, row.id, code)
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# The answer
# --------------------------------------------------------------------------- #
async def read(caller, generation_id: UUID, wait_s: float, *, replayed: bool = False) -> dict:
    """The generation's answer, after waiting up to ``wait_s`` for its end."""
    from app.services.adk_session import get_session

    deadline = time.monotonic() + wait_s
    while True:
        status, session_id = await anyio.to_thread.run_sync(_status, caller, generation_id)
        if status in POST_GENERATION_ENDED or status == NOT_STARTED or time.monotonic() >= deadline:
            break
        await asyncio.sleep(RECHECK_S)
    session = await get_session(caller.user_id, session_id, with_events=False) if session_id else None
    state = (session.state if session is not None else None) or {}
    return await anyio.to_thread.run_sync(partial(answer, caller, generation_id, state, replayed=replayed))


def _status(caller, generation_id: UUID) -> tuple[str, Optional[str]]:
    from app.services import post_generations

    db = _session()
    try:
        row = _owned(db, caller, generation_id)
        status = NOT_STARTED if post_generations.stalled(db, row) else row.status
        return status, row.session_id
    finally:
        db.close()


def answer(caller, generation_id: UUID, state: dict, *, replayed: bool = False) -> dict:
    """The generation as it stands (module docstring)."""
    from app.agents.generation_turn import answer_facts
    from app.mcp import draft_accounts
    from app.mcp.errors import remedy_for
    from app.mcp.links import studio_url
    from app.services import post_generations

    db = _session()
    try:
        row = _owned(db, caller, generation_id)
        ended = row.status in POST_GENERATION_ENDED
        body: dict[str, Any] = {"generation_id": str(row.id), "status": "queued" if row.status == CLAIMED else row.status}
        if row.session_id:
            body["studio_url"] = studio_url(row.session_id)
        if post_generations.stalled(db, row):
            body.update(status=FAILED, refusal_code=NOT_STARTED, credits=post_generations.credits(db, row), drafts=[],
                        note=NOT_STARTED_NOTE)
        elif not ended:
            body.update(next="get_generation", note=OPEN_NOTE, hint_id="generation_open")
        else:
            facts = answer_facts(state, row.id)
            drafts, accounts = _drafts(db, caller, row, state, facts["posts"])
            if accounts:
                draft_accounts.note(accounts)
            body.update(
                drafts=drafts, message=facts["message"], skills_used=facts["skills"],
                warnings=facts["warnings"], credits=post_generations.credits(db, row),
            )
            if row.refusal_code:
                body["refusal_code"] = row.refusal_code
                body.update(remedy_for(row.refusal_code))
                short = _short(row)
                if not post_generations.undone(row):
                    short.pop("message", None)  # the run's own reply says it
                body.update(short)
            body.update(_note(caller, row.status, drafts))
            refused = generation_media.refusal(row)
            if refused is not None:
                refused.pop("code", None)
                body.update(refused)  # its message, and which file (``media_failed``)
            elif row.refusal_code == NOT_STARTED:
                body["note"] = NOT_STARTED_NOTE
        if replayed:
            body["replayed"] = True
        return body
    finally:
        db.close()


def _note(caller, status: str, drafts: list[dict]) -> dict:
    """What the host does next; a draft cut to fit is said."""
    if status in (SUCCEEDED, PARTIAL):
        if not drafts:
            return {}
        cut = cut_sentence(drafts)
        if cut and caller.transport == "rest":
            # A hint_id replaces the whole note on /api/v1 (api/v1_rest_text): with more after it, the
            # route words are chosen here (as slots_ops does).
            from app.api.v1_rest_text import REST_TEXT

            return {"note": " ".join([REST_TEXT["generation_saved"]["note"], cut])}
        return {"note": " ".join(x for x in (SAVED_NOTE, cut) if x), "hint_id": "generation_saved"}
    if status == NEEDS_INPUT:
        return {"note": QUESTION_NOTE, "hint_id": "generation_question"}
    return {"note": FAILED_NOTE}


def _drafts(db, caller, row: PostGeneration, state: dict, used: dict) -> tuple[list[dict], list]:
    """The posts the generation saved, as they stand now: a draft, or ``scheduled``, ``published``… since.
    A draft's ``at`` is the date the run placed it at (its ``event_date`` is else only its creation time)."""
    from app.agents.graph.pipeline.fit_facts import FIT_KEY
    from app.models.post import Post
    from app.services import post_generations
    from app.services.studio_placement import PLACED_AT_KEY

    saved = post_generations.drafts_of(db, row.id)
    board = {
        str(p["saved_draft_id"]): p for p in state.get("posts") or [] if isinstance(p, dict) and p.get("saved_draft_id")
    }
    ids = [entry["post_id"] for entry in saved]
    posts = {p.id: p for p in db.query(Post).filter(Post.id.in_(ids), Post.user_id == caller.user_id)} if ids else {}
    out, accounts = [], []
    for entry in saved:
        post = posts.get(entry["post_id"])
        if post is None:
            continue
        kept = board.get(str(post.id)) or {}
        draft, connections = _draft(db, post, kept.get(PLACED_AT_KEY), kept.get(FIT_KEY), single=len(ids) == 1)
        draft.update(status=post.status, kind=entry["kind"], used=used.get(str(post.id)) or {})
        out.append(draft)
        accounts = accounts or connections
    return out, accounts


def cut_sentence(drafts: list[dict]) -> Optional[str]:
    """The note's line for the drafts code cut at the end to fit a hard limit (their ``cut``), or None."""
    limits = [d["cut"]["limit"] for d in drafts if isinstance(d.get("cut"), dict)]
    if not limits:
        return None
    n = len(limits)
    many = f"{n} drafts were" if n > 1 else "1 draft was"
    shown = sorted(set(limits))
    if len(shown) == 1:
        fit = f"{shown[0]:,} characters"
    else:
        fit = "their limits (" + ", ".join(f"{limit:,}" for limit in shown) + " characters)"
    return f"{many} cut at the end to fit {fit} (`cut` says how many characters were dropped)."


def _fit_fields(fact: Any, post, accounts: list[dict], single: bool = True) -> dict:
    """What code did to fit the draft (``pipeline/fit_facts``): ``cut`` and ``fit_note``, and what of
    the request the writer said it does not hold (``shortfall``, only when ``single``: the run's one
    draft), while the shared text is still the one it was done to and an account still
    posts it."""
    from app.agents.graph.pipeline.fit_facts import still_fits
    from app.services.post_variants import canonical_post_parts

    fact = still_fits(fact, canonical_post_parts(post))
    if fact is None or (accounts and all(a.get("own_text") for a in accounts)):
        return {}
    out: dict = {}
    cut = fact.get("cut")
    if isinstance(cut, dict) and all(isinstance(cut.get(k), int) for k in ("limit", "kept_chars", "dropped_chars")):
        out["cut"] = {k: cut[k] for k in ("limit", "kept_chars", "dropped_chars")}
    if isinstance(fact.get("note"), str) and fact["note"]:
        out["fit_note"] = fact["note"]
    if single and isinstance(fact.get("shortfall"), str) and fact["shortfall"].strip():
        out["shortfall"] = fact["shortfall"].strip()
    return out


def _draft(db, post, placed_at: Optional[str], fit: Any = None, single: bool = True) -> tuple[dict, list]:
    """One draft: id, links, its date (UTC, as every MCP time: the one the run placed it at, or a scheduled
    post's own), each account's parts with text, and what code did to fit it (:func:`_fit_fields`)."""
    from app.mcp import default_account
    from app.mcp.common import iso
    from app.mcp.draft_accounts import _connections, _fit
    from app.mcp.drafts_ops import _part_lengths
    from app.mcp.links import draft_url
    from app.services.post_variants import draft_target_ids, effective_post_parts, has_own_version

    keys = draft_target_ids(post)
    connections = _connections(db, post, keys)
    ordered = [connections[key] for key in draft_target_ids(post, connections) if key in connections]
    settings = post.per_connection_settings or {}
    accounts = []
    for conn in ordered:
        texts = effective_post_parts(post, conn)
        accounts.append({
            **default_account.account_ref(conn),
            "own_text": has_own_version(settings.get(str(conn.id))),
            "parts": [
                {"n": n, "text": text, **_fit(length)}
                for n, (text, length) in enumerate(zip(texts, _part_lengths(conn, texts)), start=1)
            ],
        })
    if post.status == "draft":
        at = datetime.fromisoformat(placed_at) if placed_at else None
    else:
        at = _due(db, post) if post.status == "scheduled" else post.event_date
    media = _media(db, post)
    return {
        "id": str(post.id),
        "url": draft_url(post.id),
        "at": iso(at) if at else None,
        "accounts": accounts,
        **({"media": media} if media else {}),
        **_fit_fields(fit, post, accounts, single),
    }, ordered


def _media(db, post) -> list[dict]:
    """The draft's files by part, as ``create_draft``'s answer reads them (``id``, ``type``, ``url``, ``alt_text``
    when set) with the ``part`` each is on: uploaded files only."""
    from app.services.media import get_post_media
    from app.services.posts.serialize import _group_media, _media_item, agent_media

    first, by_segment = _group_media(post, get_post_media(db, post.id))
    parts = [first, *(by_segment.get(seg.id, []) for seg in sorted(post.segments, key=lambda s: s.position))]
    return [{"part": n, **_media_item(m)} for n, items in enumerate(parts, start=1)
            for m in sorted(agent_media(items), key=lambda m: m.position)]


def _due(db, post) -> Optional[datetime]:
    """When a scheduled post goes out: its earliest waiting delivery (its ``event_date`` is when it was saved)."""
    from sqlalchemy import func

    from app.models.scheduled_post import ScheduledPost

    return db.query(func.min(ScheduledPost.scheduled_at)).filter(
        ScheduledPost.post_id == post.id, ScheduledPost.status.in_(("pending", "reminded")),
    ).scalar() or post.event_date


__all__ = [
    "READ_WAIT_DEFAULT", "READ_WAIT_MAX", "WAIT_S", "answer", "generate", "may_schedule", "read",
]
