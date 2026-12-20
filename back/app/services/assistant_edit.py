"""In-modal post assistant — quick edits on post text.

A reusable asynchronous use case that applies a user instruction (or a quick
action like "fix grammar") to the post being composed and returns the updated
text. Its model call, prompt and parse are ``post_format``'s, its credit
``assistant_credit``'s. The modal conversation is ephemeral; verified Studio and Formatter edits
hold bounded semantic evidence until the nightly sweep after seven days.
Metered as its own quota (``post_assistant``), separate from AI generations.
"""

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable
from typing import Any, TypeVar

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy.orm import Session

from app.config import settings
from app.services.loop_safe_locks import run_off_loop as off_loop
from app.models.user import User
from app.schemas.assistant import AssistantEditRequest, AssistantEditResponse
from app.services import assistant_credit
from app.services import assistant_part_scope as part_scope
from app.services import assistant_parts as parts_mode
from app.services import post_format
from app.services.assistant_action_reply import action_reply, over_cap_reply, unchanged_reply
from app.services import assistant_reply
from app.services.assistant_edit_logs import record_edit
from app.services.llm import LLMError
from app.services.coded_http_error import LOCAL_SUBSCRIPTION_REFUSED, CodedHTTPException
from app.services.llm.local_ai import SubscriptionError
from app.services.post_length import post_length

logger = logging.getLogger("app.api.routes.assistant")

# The model, its prompt, schemas and parse are the one formatter's (post_format), so an
# edit and a format are one call shape; the credit is assistant_credit's.
FREE_STATUS = assistant_credit.FREE_STATUS


def _record_edit_safely(log: dict[str, Any]) -> None:
    try:
        record_edit(**log)
    except Exception:
        logger.error(
            "Failed to dispatch assistant edit log", exc_info=True,
            extra={"failure_kind": "assistant_edit_log_write"},
        )


def _settle_success_after_response(
    reservation_id: uuid.UUID, user_id: uuid.UUID, log: dict[str, Any],
) -> None:
    """A served edit's settlement and edit log, after the response is sent.

    Runs as a FastAPI background task (Starlette's threadpool), so the user's
    wait ends at the model's answer. A process killed before it runs leaves the
    reservation to the TTL, as any unsettled one.
    """
    assistant_credit.settle_sync(reservation_id, user_id, "success")
    _record_edit_safely(log)


def _costs_nothing(
    req: AssistantEditRequest, new_post_text: str | None, new_parts: list[str] | None, needs_chat: bool = False,
) -> bool:
    """An answer that brought no edit and is not the reply someone asked for.

    A blank post that stayed blank ("the post is blank, nothing to punch up") gives
    nothing usable; a one-tap command (Format, Fix, Improve, Cut,
    Translate, Make a thread…) that comes back unchanged gave nothing either.
    A typed instruction answered without an edit stays charged: the reply is
    what was asked for. ``instruction_typed`` is the caller's fact, never read from
    the words. A request sent on to the chat (``needs_chat``) gave nothing here.
    """
    if new_post_text is not None or new_parts is not None:
        return False
    return needs_chat or not req.instruction_typed or not any(p.strip() for p in parts_mode.input_parts(req))


class _Stopped(Exception):
    """The client left (the composer's Stop) before it was served."""


_T = TypeVar("_T")


def _gone(disconnect: "asyncio.Future[bool] | None") -> bool:
    """The client has left: the route's watcher finished with True."""
    return (
        disconnect is not None and disconnect.done()
        and not disconnect.cancelled() and disconnect.result()
    )


async def _unless_gone(call: Awaitable[_T], disconnect: "asyncio.Future[bool] | None") -> _T:
    """``call``'s answer, or :class:`_Stopped` the moment the client leaves: the call
    in flight is cancelled, so the reservation is released at once and an immediate
    Retry passes the credit gate (at 5 credits it hit a 429)."""
    if disconnect is None:
        return await call
    task = asyncio.ensure_future(call)
    try:
        await asyncio.wait({task, disconnect}, return_when=asyncio.FIRST_COMPLETED)
        if _gone(disconnect):
            raise _Stopped
        return await task
    finally:
        if not task.done():
            task.cancel()


def _ms(since: float) -> int:
    return int((time.perf_counter() - since) * 1000)


async def _assistant_edit(
    req: AssistantEditRequest,
    current_user: User,
    db: Session,
    background: BackgroundTasks,
    *,
    received_at: float | None = None,
    disconnect: "asyncio.Future[bool] | None" = None,
) -> AssistantEditResponse:
    """Apply a quick edit; costs credits and records bounded audit evidence.

    ``received_at`` is the request's ``time.perf_counter()`` at receipt; the
    stage timings ride on the ``llm_call`` event (``edit_*`` properties).
    ``disconnect`` is the route's watcher, done with True when the client leaves
    (the composer's Stop aborts the fetch): a model call in flight is cancelled and
    the reservation released at once; a client gone by the time the answer is ready
    is served nothing either.
    """
    entered_at = time.perf_counter()
    # Read before the reservation commits: `expire_on_commit` would otherwise
    # make every later `current_user.<attr>` re-SELECT the row mid-request.
    user_id = current_user.id
    # Credit gate + reservation, serialised per user. Each edit costs
    # CREDIT_COST_POST_ASSISTANT via the assistant_requests row claimed here.
    reservation_id = await off_loop(assistant_credit.reserve, db, current_user)
    gate_ms = _ms(entered_at)
    settled = False
    queued = False  # the success's settlement and log run after the response
    outcome = "error"
    reply: str | None = None
    new_post_text: str | None = None
    new_parts: list[str] | None = None
    # Thread mode or a copilot action: the model answers in parts (assistant_parts).
    in_parts = parts_mode.is_parts_request(req)

    try:
        # A Make a thread of a post too short to split is answered here, with no
        # model call: the server decided it, so it costs nothing; a
        # one-tap command the model leaves unchanged is free too (_costs_nothing).
        if in_parts and parts_mode.thread_needs_no_model(req):
            outcome = "unchanged"
            reply = action_reply(req, parts_mode.AccountContext(), parts_mode.input_parts(req), None)
            await assistant_credit.settle(db, reservation_id, user=current_user, status=FREE_STATUS)
            settled = True
            return AssistantEditResponse(reply=reply, new_post_text=None, new_parts=None)

        # When an account is selected, inject that connection's resolved bio as
        # author-voice context (and its network's rules). No account → nothing
        # injected, no read.
        context_started = time.perf_counter()
        # Format / Fix grammar / Fix & format and Cut's format tail: the user's format
        # rules, from the server (post_format.format_rules), never from the client.
        rules_blocks = post_format.format_blocks(
            req,
            await off_loop(post_format.format_rules, db, user_id)
            if post_format.wants_rules(req) else None,
        )
        account = parts_mode.AccountContext()
        if req.social_connection_id:
            account = await off_loop(
                parts_mode.read_account_context, db, user_id, req.social_connection_id,
                with_samples=parts_mode.wants_profile(req),
            )
        else:
            db.rollback()
        context_ms = _ms(context_started)

        # "Cut to N" (three versions) is the single-post path; in parts it is a per-part cap.
        limit = None if in_parts else req.target_char_limit
        schema = (
            post_format.PARTS_SCHEMA if in_parts
            else post_format.CUT_SCHEMA if limit else post_format.RESPONSE_SCHEMA
        )
        system = (
            f"{post_format.SYSTEM_PROMPT} {parts_mode.PARTS_SYSTEM}" if in_parts
            else post_format.SYSTEM_PROMPT
        )
        if req.instruction_typed:
            system = f"{system} {post_format.CHAT_RULE}"
        if req.edit_part is not None:
            system = f"{system} {part_scope.SCOPE_SYSTEM}"

        async def _complete(prompt: str, call_index: int) -> object:
            props: dict[str, Any] = {
                "edit_gate_ms": gate_ms,
                "edit_context_ms": context_ms,
                "edit_call_index": call_index,
            }
            if call_index == 1:
                props["edit_pre_model_ms"] = _ms(received_at or entered_at)
            # edit_client_ms: the client call's wall time up to the answer; minus
            # latency_ms, it is any gap before the HTTP call (a cold SDK import).
            timers = {"edit_client_ms": time.perf_counter()}
            if settings.assistant_stub_model:  # a local stack only; production never sets it
                return parts_mode.stub_result(req, account)
            # A Format / Fix grammar / Fix & format runs without thinking (post_format.complete).
            return part_scope.clean_result(req, await _unless_gone(post_format.complete(
                prompt, system=system, schema=schema, user_id=user_id, props=props, timers=timers,
                thinking=req.quick_action is None,
            ), disconnect))

        try:
            prompt = (
                post_format.build_prompt(
                    req, account.bio,
                    post_block=parts_mode.parts_post_block(req),
                    extra_blocks=parts_mode.parts_extra_blocks(req, account) + rules_blocks,
                )
                if in_parts else post_format.build_prompt(
                    req, account.bio,
                    extra_blocks=parts_mode.profile_blocks(req, account) + rules_blocks,
                )
            )
            result = await _complete(prompt, 1)
        except SubscriptionError as e:  # a local subscription's refusal: its own line (services/llm/local_ai)
            outcome = "model_error"
            logger.warning("Post assistant: local subscription %s %s", e.provider, e.code)
            await assistant_credit.settle(
                db, reservation_id, user=current_user, status="failed", error_message=str(e)[:500],
            )
            settled = True
            raise CodedHTTPException(503, e.user_message, code=LOCAL_SUBSCRIPTION_REFUSED,
                                     fields={"provider": e.provider, "state": e.code})
        except LLMError as e:
            outcome = "model_error"
            logger.error("Post assistant LLM call failed: %s", e)
            await assistant_credit.settle(
                db, reservation_id, user=current_user, status="failed",
                error_message=str(e)[:500],
            )
            settled = True
            raise HTTPException(status_code=502, detail="The assistant is unavailable right now. Please try again.")

        cap: int | None = None
        over: list[int] = []
        sources: list[int | None] = []
        full = False  # the answer had no room in the post (its part maximum)
        if in_parts:
            reply, new_parts, schema_miss = parts_mode.parse_parts(result)
            before = parts_mode.input_parts(req)
            new_parts = part_scope.keep_blank_places(new_parts, before)
            new_parts = parts_mode.drop_no_op_parts(new_parts, before)
            # An Adapt of a copy that already fits is never padded (assistant_parts).
            new_parts = parts_mode.guard_adapt(req, account, before, new_parts)
            # A Make a thread of a post too short to split is no edit (assistant_parts).
            new_parts = parts_mode.guard_thread(req, before, new_parts)
            # An Improve or Adapt never pushes a copy that fit past its cap (assistant_parts).
            new_parts, kept_over = await parts_mode.keep_within_cap(
                req, account, before, new_parts, lambda block: _complete(f"{prompt}\n\n{block}", 2),
            )
            cap = parts_mode.part_cap(req, account)
            if new_parts is not None:
                # A thread's over-long part splits where it breaks; what still runs over is named.
                written = new_parts
                new_parts, over, pieces = parts_mode.fit_parts(
                    new_parts, cap, account.platform,
                    thread=len(new_parts) > 1 or req.action == "thread",
                )
                sources = part_scope.fitted_sources(before, written, pieces)
                if not part_scope.has_room(req, new_parts):
                    new_parts, over, sources, full = None, [], [], True
            if full:
                reply = unchanged_reply(req)
            elif req.action and not schema_miss:
                # A copilot action's reply names the real difference, never the model's claim.
                reply = (over_cap_reply(req, account) if kept_over
                         else action_reply(req, account, before, new_parts))
            else:
                reply = await assistant_reply.final_reply(req, result, reply, user_id)
        elif limit:
            # "Cut to N": one call, three versions, the fitting one picked here.
            reply, new_post_text, schema_miss = post_format.parse_cut(result, limit)
        else:
            reply, new_post_text = post_format.parse_result(result)
            # A length the reply states is true of the post, as its network counts it.
            reply = await assistant_reply.final_reply(
                req, result, reply, user_id,
                length=post_length(account.platform, new_post_text or req.post_text or ""))
            schema_miss = (
                not isinstance(result, dict)
                or not isinstance(result.get("reply"), str)
                or result.get("new_post_text") is not None
                and not isinstance(result.get("new_post_text"), str)
            )
        new_post_text = post_format.drop_no_op(new_post_text, req.post_text)
        outcome = (
            "schema_miss" if schema_miss
            else "changed" if new_post_text is not None or new_parts is not None else "unchanged"
        )

        # The model's own flag, for a request the user typed: a one-tap action is always an edit.
        needs_chat = req.instruction_typed and isinstance(result, dict) and result.get("needs_chat") is True
        if needs_chat and outcome == "unchanged":
            outcome = "needs_chat"
        # The whole copy goes back; the edit log keeps the part the edit was about.
        copy = new_parts
        if new_parts is not None:
            copy, over, sources = part_scope.whole_copy(req, new_parts, over, sources)
        response = AssistantEditResponse(
            reply=reply, new_post_text=new_post_text, new_parts=copy, part_sources=sources,
            part_limit=cap, parts_over_limit=over, needs_chat=needs_chat,
        )
        if _gone(disconnect):
            raise _Stopped
        if _costs_nothing(req, new_post_text, new_parts, needs_chat):
            await assistant_credit.settle(db, reservation_id, user=current_user, status=FREE_STATUS)
            settled = queued = True  # its log runs after the response, once
            background.add_task(
                _record_edit_safely,
                _edit_log(req, reservation_id, user_id, outcome, reply, new_post_text, new_parts),
            )
            return response
        background.add_task(
            _settle_success_after_response, reservation_id, user_id,
            _edit_log(req, reservation_id, user_id, outcome, reply, new_post_text, new_parts),
        )
        settled = queued = True
        return response
    except _Stopped:
        # Stopped: the client left before it was served, so nothing reached the user
        # and the credit is released; its Retry is a new, single charge.
        outcome = "stopped"
        await assistant_credit.settle(
            db, reservation_id, user=current_user, status="failed", error_message="stopped",
        )
        settled = True
        return AssistantEditResponse(reply="")
    finally:
        # Anything that escapes without settling — a 500, a client disconnect
        # cancelling the coroutine — releases the credit instead of leaving a
        # reservation to age out. The user was served nothing; they keep the
        # credit, which is how ``failed`` has always behaved.
        if not settled:
            await assistant_credit.settle(
                db, reservation_id, user=current_user, status="failed",
                error_message="unsettled",
            )
        if not queued:
            # A failure's log is written here: an error response drops background tasks.
            await off_loop(
                _record_edit_safely,
                _edit_log(req, reservation_id, user_id, outcome, reply, new_post_text, new_parts),
            )


def _edit_log(
    req: AssistantEditRequest, reservation_id: uuid.UUID, user_id: uuid.UUID,
    outcome: str, reply: str | None, new_post_text: str | None,
    new_parts: list[str] | None = None,
) -> dict[str, Any]:
    join = parts_mode.LOG_PART_JOIN.join
    in_parts = parts_mode.is_parts_request(req)
    return dict(
        request_id=reservation_id, user_id=user_id,
        caller=req.caller, ref_id=req.ref_id, outcome=outcome,
        instruction=req.instruction, selected_text=req.selected_text,
        post_before=join(parts_mode.input_parts(req)) if in_parts else req.post_text,
        reply=reply,
        post_after=join(new_parts) if new_parts is not None else new_post_text,
    )


async def assistant_edit(
    req: AssistantEditRequest, current_user: User, db: Session, background: BackgroundTasks, *,
    received_at: float | None = None, disconnect: "asyncio.Future[bool] | None" = None,
) -> AssistantEditResponse:
    """One logical request binds its subscription before reserving and keeps it through settlement."""
    from app.services.llm import local_ai

    try:
        with local_ai.source(req.ai_source):
            await local_ai.resolve_engine()
            return await _assistant_edit(req, current_user, db, background, received_at=received_at, disconnect=disconnect)
    except local_ai.SubscriptionError as exc:
        raise CodedHTTPException(503, exc.user_message, code=LOCAL_SUBSCRIPTION_REFUSED,
                                 fields={"provider": exc.provider, "state": exc.code}) from exc
