"""The upload card's API: ``/api/mcp/uploads``.

Called by ONE client: the ``media_upload`` in-chat card
(``app/mcp/widgets``), from the AI host's sandboxed iframe, cross-origin and
credential-less (``middleware/mcp_cors.py``). Not the Postory front, so not in
the OpenAPI contract (``include_in_schema=False``).

Auth is the card's upload token in ``Authorization: Bearer <token>``
(``mcp/upload_tokens.py``) — never a login JWT and never the MCP bearer.
Everything the token allows is re-checked on each use
(``mcp/upload_card_ops.authorize``). Errors are ``{code, message}``, the MCP
error body (``mcp/errors.error_body``); the card shows ``message`` verbatim.

* ``POST /api/mcp/uploads`` — multipart, one ``file``. A ``Content-Length``
  over the card's cap is refused before the body is read.
* ``GET /api/mcp/uploads`` — the part's media, the platform rule, how many
  more fit, the size caps.
* ``DELETE /api/mcp/uploads/{media_id}`` — remove one attachment of the post.

Thin by design: parsing and status codes here, everything else in
``upload_card_ops``.
"""

from __future__ import annotations

import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.mcp import errors, upload_card_ops as ops
from app.mcp.ratelimit import RateClass
from app.services.loop_safe_locks import run_off_loop

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/mcp/uploads", tags=["mcp-uploads"], include_in_schema=False)

#: ``code`` → HTTP status. Anything unlisted is 400 (a refusal the card shows).
_STATUS = {
    "upload_link_expired": 401,
    "app_disconnected": 401,
    "rate_limited": 429,
    "too_large": 413,
    "length_required": 411,
    "not_found": 404,
    "conflict": 409,
    "temporarily_unavailable": 503,
    "storage_unavailable": 503,
    "internal_error": 500,
}

#: The most a request may declare: the card's video cap plus the envelope.
MAX_REQUEST_BYTES = ops.CARD_VIDEO_MAX + ops.MULTIPART_OVERHEAD


def _token(request: Request) -> Optional[str]:
    header = request.headers.get("authorization") or ""
    scheme, _, value = header.partition(" ")
    return value.strip() if scheme.lower() == "bearer" and value.strip() else None


def _error(exc: BaseException) -> JSONResponse:
    body = errors.error_body(exc)
    code = str(body.get("code") or "internal_error")
    if code == "internal_error":
        logger.error("upload card request failed", exc_info=exc,
                     extra={"failure_kind": "mcp_upload_card_error"})
    status = _STATUS.get(code)
    if status is None:
        status = 403 if isinstance(exc, errors.Denied) else 400
    out = {"code": code, "message": str(body.get("message") or "")}
    if isinstance(body.get("hint"), str):
        out["hint"] = body["hint"]
    return JSONResponse(out, status_code=status, headers={"Cache-Control": "no-store"})


def _ok(body: dict) -> JSONResponse:
    return JSONResponse(body, headers={"Cache-Control": "no-store"})


@router.post("")
async def upload_file(request: Request):
    """One file onto the token's draft part."""
    try:
        declared = request.headers.get("content-length")
        if declared is None or not declared.isdigit():
            raise errors.McpFailure(
                "The upload had no size. Try again.", code="length_required"
            )
        if int(declared) > MAX_REQUEST_BYTES:
            raise errors.McpFailure(
                f"That file is larger than {ops.CARD_VIDEO_MAX // (1024 * 1024)} MB, "
                "the most the upload card takes.",
                code="too_large",
            )
        access = await run_off_loop(ops.authorize, _token(request), RateClass.MEDIA)
        form = await request.form(max_files=1, max_fields=1)
        try:
            upload = form.get("file")
            if upload is None or isinstance(upload, str) or not hasattr(upload, "file"):
                raise errors.McpFailure(
                    "The upload carried no file. Pick the file again.",
                    code="validation_failed",
                )
            body = await run_off_loop(ops.upload, access, upload.file, upload.filename)
        finally:
            await form.close()
    except Exception as exc:  # noqa: BLE001 — every failure is a {code, message}
        return _error(exc)
    return _ok(body)


@router.get("")
async def upload_state(request: Request):
    """The token's part as the card draws it."""
    try:
        access = await run_off_loop(ops.authorize, _token(request), RateClass.READ)
        body = await run_off_loop(ops.state, access)
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    return _ok(body)


@router.delete("/{media_id}")
async def remove_file(media_id: str, request: Request):
    """Remove one attachment of the token's post."""
    try:
        # The token first: a bad id is a 404 only to a caller who may ask.
        access = await run_off_loop(ops.authorize, _token(request), RateClass.DELETE)
        try:
            parsed = UUID(media_id)
        except ValueError:
            raise errors.McpFailure(
                "That attachment is not on this draft.", code="not_found"
            ) from None
        body = await run_off_loop(ops.remove, access, parsed)
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    return _ok(body)
