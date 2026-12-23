"""The ``/api/v1`` REST adapter: one Postory operation per route, answered as
JSON, refused as RFC 9457 ``application/problem+json`` (

A public route is a thin pydantic model plus ``await invoke("<operation>",
caller, **params)``. The operation is a registered MCP tool's body
(``registry.TOOL_MANIFEST``) or a REST-only one (:data:`API_OPERATIONS`,
``@api_operation``: ``/me``, later webhooks and media presign), and it runs
once through ``guard.run_guarded`` — the pauses, scope, the rate limit (taken
once), the kill switch, the timeout and the audit row are the MCP call's own,
so a call costs exactly what the same MCP call costs.

Every refusal — an ``McpFailure`` from the guard or the body, a missing key
(``api_key_auth.require_api_key``'s 401), a bad query parameter — leaves
through :func:`problem_response`, whose status is :data:`STATUS_BY_CODE` first
and the failure's class second. ``tests/unit/api_v1/test_problem_status.py``
fails on any ``McpFailure`` code raised in ``app/`` that the table leaves out.

Routers use :class:`ProblemRoute` so a refusal raised before the handler (the
key dependency, query validation) gets the same problem+json shape.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Optional

import anyio.to_thread
from fastapi import HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from fastmcp.tools import ToolResult

from app.api.v1_rest_text import rest_text
from app.config import settings
from app.mcp import arg_vocab, auth, errors, guard, identity
from app.mcp.auth import McpCaller
from app.mcp.gates import access_paused_denial, app_paused_denial
from app.mcp.ratelimit import RateClass
from app.mcp.registry import DEFAULT_TIMEOUTS, TOOL_MANIFEST, ToolClass, ToolSpec

logger = logging.getLogger(__name__)

PROBLEM_TYPE_BASE = f"{settings.public_origin()}/docs/api/errors#"

#: Machine code -> HTTP status. Checked before the failure's class
#: (:func:`status_for`); every ``McpFailure`` code literal in ``app/`` must be
#: here (the test above), so a new refusal is a reviewed status, never a guess.
STATUS_BY_CODE: dict[str, int] = {
    # The request itself is wrong.
    **dict.fromkeys((
        "invalid_argument", "validation_failed", "local_subscription_disabled", "bad_cursor", "preflight_failed",
        "not_a_web_url", "unreachable_url", "parameter_retired", "part_out_of_range",
        "empty_file", "profile_private", "media_folder_ambiguous",
        # The account's network does not take the act (``networks.capability_gate``).
        "capability_unsupported",
        # A run's skills past the cap.
        "skill_limit_reached",
        # A request whose elements, put in, pass the chat's limit.
        "element_message_too_long",
        # Its items' images pass the photos one message takes.
        "element_too_many_photos",
        # A document with no text to read (a scan) or a broken or locked one.
        "unreadable_document",
        # An uploaded image or video whose bytes are none, or damaged.
        "unreadable_image", "unreadable_video",
        # An image quote whose prompt's elements hold more images than the model takes.
        "too_many_references",
        # An account's `network_settings` its network's model or the cover check refuses.
        "network_settings_invalid", "cover_unavailable", "cover_unsupported_type", "cover_too_large",
        # An Auto-plug with no action or a reply past an account's limit; a repeat
        # ending before its first copy.
        "auto_plug_no_action", "auto_plug_reply_too_long", "repeat_until_before_first",
        # A `network_settings` field the creator picks on Postory's review screen.
        "creator_preview",
        # A URL that is no readable RSS or Atom feed; `reason` is the fetch or parse code.
        "feed_unreadable",
        # A generate_post run past its own `max_credits` before it did anything: a higher one is the fix.
        "budget_exceeded",
        # A label name of spaces only; past 40 characters or a colour off the
        # palette fails the request's own validation first.
        "label_name_invalid",
        # A Set: a blank name, a draft with no account or past
        # 10, every account of the Set disconnected.
        "set_name_invalid", "set_no_accounts", "set_too_many_accounts", "set_accounts_gone",
        # A tool connector's policy: no tool by that name, or `always` on a destructive tool.
        "tool_connector_unknown_tool", "tool_connector_policy_locked",
        # An AI video request its model does not take, or whose photo is
        # no live image of the user's (`video_ops._MESSAGES`); a post
        # target before the store takes one.
        "prompt_required", "prompt_too_long", "model_unknown", "model_retired",
        "aspect_not_supported", "duration_not_supported", "resolution_not_supported", "sound_not_supported",
        "frame_not_supported", "reference_unavailable", "reference_not_image", "target_not_supported",
        # Its reference videos: a model that takes none, too many, too long, not a video.
        "reference_not_supported", "reference_too_long", "reference_not_video",
        # Its reference photos: a model that takes none (with `models`), too many.
        "reference_photo_not_supported", "too_many_reference_photos",
        # Its reference audio: a model that takes none (with `models`), too many, a length it refuses,
        # not MP3 / WAV, not audio.
        "reference_audio_not_supported", "too_many_reference_audios", "reference_audio_length",
        "reference_audio_format", "reference_not_audio",
        # A frame with references (the model keeps the frame and drops them).
        "frame_with_references",
        # Continue a video: a model that can neither extend it nor start on its last frame (with
        # `models`), a start frame beside a continuation that starts on that last frame.
        "continue_not_supported", "continue_with_start_frame",
        # Save frame: a moment past the video's end, a video whose frame can't be decoded.
        "frame_time_out_of_range", "frame_unreadable",
        # Audio edit: nothing to change, too many parts, a range outside its file, a result or files past
        # the cap, a file that can't be read, an edit past its time.
        "audio_edit_nothing", "audio_edit_too_many", "audio_range_invalid", "audio_too_long", "audio_too_large",
        "audio_unreadable", "audio_edit_timeout",
        # A video's read: longer than an hour, no video, or the file or the model gave nothing (free; try again).
        "video_too_long", "not_a_video", "video_read_failed",
        # Recreate in 1080p: no video named, an upscaler we lack, a video 1080p already, longer than
        # the upscaler takes (with `max_seconds`), of no known size; any other refusal of it.
        "video_id_required", "upscaler_unknown", "upscale_not_needed", "upscale_too_long", "upscale_size_unknown",
        # Change in a video: no words, a changer we lack, photos FLUX can't take, a clip past its
        # lengths (with `max` / `min`), of no known size.
        "change_prompt_required", "changer_unknown", "change_photos_not_supported", "change_too_long",
        "change_too_short", "change_size_unknown",
        # Put on a background: an image it can't take, no background named, one it can't read, an
        # element with several images (`images` lists them).
        "image_animated", "image_unreadable", "image_too_large", "background_required", "background_unreadable",
        "background_which",
        "refused",
    ), 422),
    # A library write that deletes files, from a caller that may not (
    # `media_manage_ops`): never on /api/v1, which may; reviewed all the same.
    "media_delete_in_app": 403,
    "length_required": 411,
    "unauthorized": 401,
    "credit_limit": 402,
    "trial_limit": 402,  # past what the free trial includes: the plan to start
    "plan_limit": 402,  # more than the plan has of a feature: the plan to move to
    # Not allowed for this key, account or plan.
    **dict.fromkeys((
        "forbidden", "scope_required", "insufficient_scope", "access_paused", "app_paused",
        "account_blocked", "email_unverified", "read_only", "subscription_required",
        "plan_required", "private_address", "app_disconnected",
        # A network in preview named by a user it is not open to.
        "network_not_available",
        # `always` on a tool connector's write tool: the user's own act in Settings → Connectors.
        "tool_connector_policy_in_app_only",
    ), 403),
    **dict.fromkeys((
        "not_found", "post_not_found", "media_not_found", "account_not_found", "account_gone",
        "media_folder_not_found", "set_not_found",
        # Save frame: none of the caller's videos has that id.
        "video_not_found",
        # Put on a background: no image of the caller's, no such background.
        "image_not_found", "background_not_found",
    ), 404),
    # The state does not allow it now; the client reads `code` and acts.
    **dict.fromkeys((
        "conflict", "already_finished", "already_published", "outcome_unconfirmed", "already_publishing",
        "already_running", "already_scheduled", "idempotency_conflict", "draft_changed",
        "delivery_changed", "quote_changed", "confirmation_expired", "confirmation_mismatch",
        "import_active", "account_choice_required", "reconnect_required",
        "connection_suspended", "browser_approval_required", "approval_pending",
        "duplicate_content", "partial_delivery", "reply_already_answered",
        "reply_one_at_a_time", "draft_archived",
        # A "next_slot" request on an account whose posting slots are off:
        # give `scheduled_at` a time.
        "slots_off",
        # The account's posting pace (`mcp/pace_ops`, PaceRefused codes): the
        # time asked for is taken; `next_allowed_at` names the next one. A
        # RateLimited on MCP, but no Retry-After here: for a schedule, waiting
        # never frees the time asked for (11-19: 429 Retry-After: 518998).
        "posting_too_often", "daily_post_limit", "replying_too_often", "reply_daily_limit",
        # MCP answers these setup states as a normal result; REST refuses them.
        "no_account", "no_x_account", "unsupported_platform",
        # The account's network takes no new post now (``registry.require_publishing_enabled``).
        "network_paused",
        # An account's writing profile is not ready for its switch (`update_instructions`).
        "writing_profile_not_ready",
        # An Auto-plug that already ran, or that no delivery of the post would run.
        "auto_plug_settled", "auto_plug_unavailable",
        # A library file posts or elements hold, deleted without `force`; a folder name taken in its place.
        "asset_in_use", "media_folder_exists",
        # A feed the user already follows (`feed_id` names it) or a full feed list.
        "feed_exists", "feed_limit",
        # Too few posts for a writing profile (`posts`, `min_posts`).
        "voice_needs_posts",
        # A label name the user already has (`label_id`), or a full list.
        "label_name_taken", "label_limit_reached",
        # A Set name the user already has (`set_id`), a full list, a Set saved by a newer version.
        "set_name_taken", "set_limit_reached", "set_unreadable",
        # A sent post's edit: several deliveries take one and none was named
        # (`deliveries` lists them), or none takes one now (each says why).
        "delivery_choice_required", "not_editable",
        # A delivery the calendar's remove refuses: still queued, in flight or
        # delivered (`status`), or a failed thread whose first parts are live.
        "delivery_not_removable", "thread_part_live",
        # A TikTok delivery its account's owner has not confirmed for this content and time: `preview_url`.
        "tiktok_consent_required",
        # A client review asked for a post that is no draft or scheduled post, or
        # a draft with no account (`services/post_review` codes).
        "review_not_a_draft", "review_no_accounts",
        # A disconnect of an account with queued deliveries, without `force`
        # (`queued_deliveries` counts them).
        "account_has_queued_posts",
        # A renewal resumed after its period ended: bought again in the app (`tools_renewals`).
        "plan_not_active", "storage_not_active", "channels_not_active",
        # A hero's voice (`generate_voice`): the connected service refused it (`service_said`), its connection
        # changed since the quote, or its sample found no room in the library.
        "voice_refused", "voice_service_unready", "voice_not_saved",
        # Put on a background: its background or its original was deleted, or the draft's picture changed meanwhile.
        "background_gone", "original_gone", "media_swap_gone",
    ), 409),
    **dict.fromkeys(("media_expired", "upload_link_expired", "upload_not_found"), 410),
    # A video over the plan's size (`plan_limits.check_video_size`): retrying
    # later never fits it, so not the LimitExceeded class's 429.
    **dict.fromkeys(("too_large", "video_size_limit"), 413),
    **dict.fromkeys(("unsupported_media_type", "not_an_image"), 415),
    "method_not_allowed": 405,
    "rate_limited": 429,
    # Two AI videos of the account are being made: one ends within minutes.
    "too_many_running": 429,
    # The library has no room (`plan_limits.check_library_room`); a LimitExceeded.
    "media_library_full": 429,
    # Plan caps with a `reset_at` (LimitExceeded): Retry-After until it.
    **dict.fromkeys(("upload_bytes_daily_limit", "scheduled_posts_limit", "publishing_limit"), 429),
    # The plan's connected-account cap (`plan_limits.connections`).
    "social_account_limit": 403,
    **dict.fromkeys((
        "writes_disabled", "publish_disabled", "temporarily_unavailable", "local_subscription_refused", "provider_busy",
        "storage_unavailable",
        # Other audio edits hold the server's slots: free in seconds (`retry_after`).
        "audio_edit_busy",
        # A tool connector's tokens cannot be read or deleted here now.
        "tool_connector_encryption_unavailable",
    ), 503),
    "timeout": 504,
    # ElevenLabs or MiniMax did not answer in time: the voice may be made and its credits spent there.
    "voice_unknown": 504,
    "internal_error": 500,
}


def status_for(exc: BaseException, code: Optional[str]) -> int:
    """The HTTP status of a refusal: the code table, then the failure's class."""
    if code in STATUS_BY_CODE:
        return STATUS_BY_CODE[code]
    if isinstance(exc, TimeoutError):
        return 504
    if isinstance(exc, errors.Denied):
        return 403
    if isinstance(exc, errors.RateLimited):
        return 429
    if isinstance(exc, errors.Unavailable):
        return 503
    if isinstance(exc, errors.McpFailure):
        return 400
    if isinstance(exc, HTTPException):
        return exc.status_code
    from app.services.plan_limits import LimitExceeded

    if isinstance(exc, LimitExceeded):
        return exc.http_status
    if isinstance(exc, ValueError):
        return 422
    return 500


def _retry_after(body: dict) -> Optional[str]:
    """Seconds until ``reset_at`` / ``next_allowed_at`` (ISO), or ``retry_after``
    itself (seconds), at least 1."""
    seconds = body.get("retry_after")
    if isinstance(seconds, int) and not isinstance(seconds, bool):
        return str(max(1, seconds))
    for key in ("reset_at", "next_allowed_at"):
        value = body.get(key)
        if not isinstance(value, str):
            continue
        try:
            when = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return str(max(1, int((when - datetime.now(timezone.utc)).total_seconds() + 0.999)))
    return None


class ProblemResponse(JSONResponse):
    media_type = "application/problem+json"

    def render(self, content: Any) -> bytes:
        return json.dumps(content, ensure_ascii=False, separators=(",", ":"), default=str).encode()


class ApiJSONResponse(JSONResponse):
    """A success answer, non-ASCII kept as is (the app's default response class)."""

    def render(self, content: Any) -> bytes:
        return json.dumps(content, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def problem_response(exc: BaseException, caller: Optional[McpCaller] = None) -> ProblemResponse:
    """``exc`` as RFC 9457 problem+json: ``type``, ``title``, ``status``, then
    the MCP error body (``code``, ``message``, its fields) and ``acting_as``."""
    if isinstance(exc, TimeoutError):
        body = {"code": "timeout", "message": "Postory took too long to answer. Try a smaller request."}
    else:
        body = errors.error_body(exc)
    code = str(body.get("code") or "internal_error")
    status = status_for(exc, code)
    problem = {
        "type": PROBLEM_TYPE_BASE + code,
        "title": code.replace("_", " ").capitalize(),
        "status": status,
        # An instruction that names an MCP tool, in REST words (`v1_rest_text`).
        **rest_text(body),
        **(identity.block(caller) if caller is not None else {}),
    }
    headers = dict(getattr(exc, "headers", None) or {})
    if status == 429 and (retry := _retry_after(body)):
        headers["Retry-After"] = retry
    return ProblemResponse(jsonable_encoder(problem), status_code=status, headers=headers or None)


#: A refusal of the whole body (not one field of it): what to send instead.
_BODY_NOT_JSON = (
    "The request body must be a JSON object sent with the header Content-Type: application/json "
    "(curl -d alone sends a form)."
)
_BODY_MISSING = "This route takes a JSON object body, sent with the header Content-Type: application/json."


def _validation_problem(
    exc: RequestValidationError, content_type: str = "", caller: Optional[McpCaller] = None,
) -> ProblemResponse:
    issues = [
        {"field": ".".join(str(p) for p in err.get("loc", ())[1:]) or None, "message": err.get("msg")}
        for err in exc.errors()
    ]
    message = "A request parameter is not valid."
    whole_body = [err for err in exc.errors() if tuple(err.get("loc", ())) == ("body",)]
    # A JSON object our own model-level check refused (a ``model_validator``'s
    # ValueError, ``value_error`` at ``body``): that check's sentence, without
    # pydantic's "Value error, " prefix (`{}` read "must be a JSON object").
    checked = [err for err in whole_body if err.get("type") == "value_error"]
    not_json = [err for err in exc.errors() if err.get("type") == "json_invalid"]
    if not_json:
        # Refused while the request is read: its `loc` is ("body", <character
        # position>), which read as field "1".
        err = not_json[0]
        loc = tuple(err.get("loc", ()))
        where = f" at character {loc[1]}" if len(loc) > 1 and isinstance(loc[1], int) else ""
        reason = str((err.get("ctx") or {}).get("error") or "it does not parse")
        message = f"The body is not valid JSON: {reason}{where}."
        issues = [{"field": "body", "message": f"{reason}{where}"}]
    elif checked:
        message = " ".join(_check_sentence(err) for err in checked)
        issues = [
            {"field": "body", "message": _check_sentence(err)} if tuple(err.get("loc", ())) == ("body",) else issue
            for err, issue in zip(exc.errors(), issues)
        ]
    elif whole_body:
        # The body as a whole is refused: no JSON, or none at all. Its field
        # is `body`, and the message says how to send one (first-try 11-19:
        # `curl -d` without the header answered "Input should be a valid
        # dictionary or object to extract fields from", field null).
        json_sent = content_type.split(";")[0].strip().lower().endswith("json")
        missing = any(err.get("type") == "missing" for err in whole_body)
        if missing and not content_type:
            message = _BODY_MISSING
        elif not json_sent:
            message = _BODY_NOT_JSON
        else:
            message = "The request body must be a JSON object."
        for issue in issues:
            if issue["field"] is None:
                issue["field"] = "body"
    return problem_response(
        errors.McpFailure(message, code="validation_failed", issues=issues), caller,
    )


def _check_sentence(err: dict) -> str:
    """A model check's own message: the ValueError it raised (``ctx.error``), not
    pydantic's ``msg`` with its "Value error, " prefix."""
    raised = (err.get("ctx") or {}).get("error")
    text = str(raised) if raised is not None else str(err.get("msg") or "")
    return text.removeprefix("Value error, ").strip()


class ProblemRoute(APIRoute):
    """An ``APIRoute`` whose refusals before the handler (the key dependency's
    401, query validation) are problem+json too, like the handler's own. A
    validation refusal after the key was verified carries ``acting_as`` like
    every other problem (``api_key_auth`` leaves the caller on the request).
    Its description and summary name money only where the edition sells it
    (``edition_doc``)."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        from app.edition_doc import sold_doc

        self.description = sold_doc(self.description)
        self.summary = sold_doc(self.summary)

    def get_route_handler(self) -> Callable:
        handler = super().get_route_handler()

        async def problem_handler(request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as exc:
                caller = getattr(request.state, "api_caller", None)
                if caller is None and any(err.get("type") == "json_invalid" for err in exc.errors()):
                    # Refused before the key dependency ran: read the key here.
                    from app.api.api_key_auth import caller_if_valid

                    caller = await caller_if_valid(request)
                return _validation_problem(exc, request.headers.get("content-type", ""), caller)
            except HTTPException as exc:
                return problem_response(exc)

        return problem_handler


#: Where the public API lives; ``http_exception_handler`` answers its
#: unmatched paths and methods as problem+json.
V1_PREFIX = "/api/v1/"


async def http_exception_handler(request: Request, exc: Exception) -> Response:
    """The app's ``HTTPException`` handler: under ``/api/v1/`` a path no route
    matches is ``404 not_found`` and a public route called with another method
    ``405 method_not_allowed``, both problem+json (B7 qa: FastAPI's bare
    ``{"detail": "Not Found"}``). A 404 a route raises itself, and everything
    outside the public API, keep FastAPI's own answer."""
    from fastapi.exception_handlers import http_exception_handler as default_handler

    if request.url.path.startswith(V1_PREFIX):
        route = request.scope.get("route")
        status_code = getattr(exc, "status_code", None)
        if status_code == 404 and route is None:
            return problem_response(errors.McpFailure(
                "No such Postory API route. The routes are in GET /api/v1/openapi.json.", code="not_found",
            ))
        if status_code == 405 and "x-postory-operation" in (getattr(route, "openapi_extra", None) or {}):
            response = problem_response(errors.McpFailure(
                "This route does not take that HTTP method; see the Allow header.", code="method_not_allowed",
            ))
            if allow := (getattr(exc, "headers", None) or {}).get("Allow"):
                response.headers["Allow"] = allow
            return response
    return await default_handler(request, exc)


# --------------------------------------------------------------------------- #
# REST-only operations
# --------------------------------------------------------------------------- #
#: Operations only ``/api/v1`` serves (media upload, a single re-time, and the
#: permanent deletes ``delete_draft`` / ``bulk_delete_drafts``).
#: Same ``ToolSpec`` as a tool, so the same guard; never in ``TOOL_MANIFEST``,
#: so the MCP catalog does not grow.
API_OPERATIONS: dict[str, ToolSpec] = {}


def api_operation(
    *, scope: str, tool_class: ToolClass, title: str,
    rate_class: Optional[RateClass] = None, timeout_s: Optional[float] = None,
    destructive: bool = False,
    summarize_args: Optional[Callable[[dict], dict]] = None,
    extract_targets: Optional[Callable[[dict, Any], dict]] = None,
    summarize_result: Optional[Callable[[Any], dict]] = None,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Register ``fn`` (named by ``fn.__name__``) as a REST-only operation.
    The audit hooks are ``@mcp_tool``'s, read by ``guard.run_guarded`` the same
    way: a retired tool kept on REST (``delete_draft``) keeps
    its audit row."""

    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        name = fn.__name__
        if name in API_OPERATIONS or name in TOOL_MANIFEST:
            raise RuntimeError(f"Duplicate Postory operation name: {name}")
        API_OPERATIONS[name] = ToolSpec(
            name=name, scope=scope, tool_class=tool_class,
            rate_class=rate_class if rate_class is not None else RateClass(tool_class.value),
            timeout_s=timeout_s if timeout_s is not None else DEFAULT_TIMEOUTS[tool_class],
            fn=fn, title=title, body=fn, destructive=bool(destructive),
            summarize_args=summarize_args, extract_targets=extract_targets,
            summarize_result=summarize_result, choices=arg_vocab.literal_choices(fn),
        )
        return fn

    return decorator


def operation_spec(op: str) -> ToolSpec:
    spec = TOOL_MANIFEST.get(op) or API_OPERATIONS.get(op)
    if spec is None or spec.body is None:
        raise LookupError(f"Unknown Postory operation: {op}")
    return spec


async def run_operation(op: str, caller: McpCaller, /, **kwargs: Any) -> Any:
    """Run ``op`` once for ``caller`` through the guard and return its answer;
    a refusal is raised as is (``McpFailure`` and kin). For a route that runs
    several operations in sequence (``POST /posts``), each its own guard pass.

    A parameter the client left out (``None``) is not passed, so the
    operation's own default applies, as on MCP."""
    caller = replace(caller, transport="rest")
    kwargs = {name: value for name, value in kwargs.items() if value is not None}
    if op in TOOL_MANIFEST:
        return await guard.invoke(op, caller, **kwargs)
    with auth.acting_as_caller(caller):
        return await guard.run_guarded(operation_spec(op), caller, kwargs, transport="rest")


async def invoke(op: str, caller: McpCaller, /, *, status_code: int = 200, **kwargs: Any) -> Response:
    """Run ``op`` once for ``caller`` and answer it: JSON (``status_code``, 200
    unless the route creates something), or problem+json."""
    try:
        result = await run_operation(op, caller, **kwargs)
    except Exception as exc:  # noqa: BLE001 — the guard already audited and logged it
        return problem_response(exc, caller)
    return json_answer(result, status_code)


def json_answer(result: Any, status_code: int = 200) -> Response:
    """A success answer; a note naming an MCP tool in REST words (``v1_rest_text``). A tool that also shows an AI
    app a picture (``ToolResult``) answers its structured part alone."""
    if isinstance(result, ToolResult):
        result = result.structured_content
    return ApiJSONResponse(rest_text(jsonable_encoder(result)), status_code=status_code)


# --------------------------------------------------------------------------- #
# Idempotency-Key
# --------------------------------------------------------------------------- #
IDEMPOTENCY_HEADER = "Idempotency-Key"
#: How long a key's first answer is replayed.
IDEMPOTENCY_TTL_S = 24 * 3600
#: How long a key is held while its first request runs (a publish waits up to
#: ~11 s per account for its outcome; ten accounts and the draft fit).
IDEMPOTENCY_PENDING_TTL_S = 300
IDEMPOTENCY_KEY_MAX = 255
_IDEMPOTENCY_PREFIX = "api:v1:idem:"
_PROGRESS_SUFFIX = ":progress"


def _idempotency_redis():
    from app.services.task_redis import get_redis

    return get_redis()


def _request_fingerprint(request: Request, body: bytes) -> str:
    digest = hashlib.sha256()
    for piece in (request.method, request.url.path, request.url.query):
        digest.update(piece.encode())
        digest.update(b"\0")
    digest.update(body)
    return digest.hexdigest()


class IdempotencyProgress:
    """What a several-step request already did under its ``Idempotency-Key``
    (``POST /posts``: the draft it created). ``values`` holds what an earlier
    attempt saved; :meth:`save` writes a step's result before the next step
    runs, kept 24 hours beside the key. A retry after an attempt that was not
    stored (a 429, a 5xx, a crash) reads it and resumes instead of redoing a
    committed step; a stored answer drops it."""

    def __init__(self, slot: Optional[str] = None, fingerprint: str = "", values: Optional[dict] = None) -> None:
        self._key = slot + _PROGRESS_SUFFIX if slot else None
        self._fp = fingerprint
        self.values: dict = dict(values or {})

    async def save(self, **fields: Any) -> None:
        self.values.update(fields)
        if self._key is None:
            return
        record = json.dumps({"fp": self._fp, "values": self.values})
        try:
            await anyio.to_thread.run_sync(lambda: _idempotency_redis().set(self._key, record, ex=IDEMPOTENCY_TTL_S))
        except Exception:  # noqa: BLE001 — the step stands; only its resume is lost
            logger.warning("v1 idempotency progress write failed", exc_info=True)


def _idempotency_conflict(message: str, **fields: Any) -> errors.McpFailure:
    return errors.McpFailure(message, code="idempotency_conflict", **fields)


async def idempotent(
    request: Request, caller: McpCaller, answer: Callable[..., Awaitable[Response]], *, resumable: bool = False,
) -> Response:
    """Honour an ``Idempotency-Key`` header on a POST: the first answer for
    that key, this user and this API key or grant is stored for 24 hours and replayed as is (with
    ``Idempotent-Replayed: true``), so a retry never runs the operations — nor
    takes the rate limit — again. The same key with a different request is
    ``idempotency_conflict``; one whose first request is still running too.

    A 5xx or 429 answer is not stored (the retry should run). ``resumable``:
    ``answer`` takes an :class:`IdempotencyProgress`, so that retry resumes
    after the steps the first attempt committed. No header: the request runs
    as usual. Redis down with a header: refused (503) rather than risk a second
    publish."""
    raw = request.headers.get(IDEMPOTENCY_HEADER)
    if raw is None:
        return await (answer(IdempotencyProgress()) if resumable else answer())
    key = raw.strip()
    if not key or len(key) > IDEMPOTENCY_KEY_MAX:
        return problem_response(errors.McpFailure(
            f"{IDEMPOTENCY_HEADER} must be 1 to {IDEMPOTENCY_KEY_MAX} characters.",
            code="invalid_argument",
        ), caller)
    # The guard's pause checks, before any replay: a stored answer is never
    # handed to a caller whose account access or app is paused now.
    if caller.access_paused:
        return problem_response(access_paused_denial(), caller)
    if caller.grant_paused:
        return problem_response(app_paused_denial(), caller)
    fingerprint = _request_fingerprint(request, await request.body())
    # Keyed by the user and the key (grant) that sent it: one key's stored
    # answer is never replayed to another key of the same user.
    slot = (
        _IDEMPOTENCY_PREFIX + f"{caller.user_id}:{caller.grant_id or '-'}:"
        + hashlib.sha256(key.encode()).hexdigest()
    )
    pending = json.dumps({"state": "pending", "fp": fingerprint})

    resumed: dict = {}

    def _claim() -> Optional[str]:
        client = _idempotency_redis()
        if client.set(slot, pending, nx=True, ex=IDEMPOTENCY_PENDING_TTL_S):
            if resumable:
                earlier = json.loads(client.get(slot + _PROGRESS_SUFFIX) or "{}")
                if earlier.get("fp") == fingerprint:
                    resumed.update(earlier.get("values") or {})
            return None
        return client.get(slot) or pending

    try:
        stored = await anyio.to_thread.run_sync(_claim)
    except Exception:  # noqa: BLE001 — Redis down: no replay guarantee, no run
        logger.warning("v1 idempotency store unavailable", exc_info=True)
        return problem_response(errors.Unavailable(
            "Postory cannot honour the Idempotency-Key right now; nothing was done. Try again shortly.",
            code="temporarily_unavailable",
        ), caller)
    if stored is not None:
        record = json.loads(stored)
        if record.get("fp") != fingerprint:
            return problem_response(_idempotency_conflict(
                f"This {IDEMPOTENCY_HEADER} was used with a different request; use a new key."
            ), caller)
        if record.get("state") == "pending":
            return problem_response(_idempotency_conflict(
                f"A request with this {IDEMPOTENCY_HEADER} is still running; retry in a few seconds.",
                in_progress=True,
            ), caller)
        replay = Response(
            content=record["body"].encode(), status_code=int(record["status"]),
            media_type=record.get("media_type") or ApiJSONResponse.media_type,
        )
        replay.headers["Idempotent-Replayed"] = "true"
        return replay

    try:
        response = await (answer(IdempotencyProgress(slot, fingerprint, resumed)) if resumable else answer())
    except BaseException:
        await anyio.to_thread.run_sync(lambda: _idempotency_redis().delete(slot))
        raise
    keep = response.status_code < 500 and response.status_code != 429
    done = json.dumps({
        "state": "done", "fp": fingerprint, "status": response.status_code,
        "media_type": response.media_type, "body": bytes(response.body).decode(),
    }) if keep else None

    def _finish() -> None:
        client = _idempotency_redis()
        if done is None:
            client.delete(slot)
        else:
            client.set(slot, done, ex=IDEMPOTENCY_TTL_S)
            client.delete(slot + _PROGRESS_SUFFIX)

    try:
        await anyio.to_thread.run_sync(_finish)
    except Exception:  # noqa: BLE001 — the answer stands; a retry may re-run
        logger.warning("v1 idempotency store write failed", exc_info=True)
    return response
