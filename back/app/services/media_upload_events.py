"""Upload attempt events: the retained source of MEDIA's upload success rate.

An unconfirmed upload row is swept within the hour and a refusal or a
duplicate writes no row at all, so the rows cannot say how many uploads
succeeded. Each upload surface (post media, library, chat photos, the v1 API's
presign and attach, an AI app's ``upload_media``) reports its presign and its confirm here instead, from the route, as
``media_upload_requested`` and ``media_upload_confirmed``.

Privacy: ids, codes, sizes and the MIME type only — never a file name, an R2
key, a URL or a prompt (user media are private). A refusal is named by its
HTTP status and the structured code the exception already carries (a
``CodedHTTPException``'s or ``LimitExceeded``'s ``code``, or the
``refusal_code`` :func:`tag_refusal` put on a plain ``HTTPException``) — never
by its message text. Capturing never changes a response:
``analytics.capture`` swallows its own failures and so does this module.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import NAMESPACE_URL, UUID, uuid5

from app.services.analytics import capture

logger = logging.getLogger(__name__)

SURFACE_POST = "post"
SURFACE_LIBRARY = "library"
SURFACE_CHAT = "chat"
SURFACE_API = "api"
#: An AI app that sends the file itself (``mcp/tools_media_upload``).
SURFACE_MCP = "mcp"

OUTCOME_PRESIGNED = "presigned"
OUTCOME_DUPLICATE = "duplicate"
OUTCOME_REFUSED = "refused"
OUTCOME_OK = "ok"
OUTCOME_FAILED = "failed"

#: Structured names for the plain ``HTTPException`` refusals of the upload
#: paths (their body stays as it was; only this attribute is added).
TOO_LARGE = "too_large"
UNSUPPORTED_TYPE = "unsupported_type"
TOO_MANY_PENDING = "too_many_pending"
POST_NOT_FOUND = "post_not_found"
POST_NOT_EDITABLE = "post_not_editable"
POST_MEDIA_FULL = "post_media_full"
NOT_FOUND = "not_found"
NOT_PENDING = "not_pending"
SIZE_MISMATCH = "size_mismatch"
EMPTY_FILE = "empty_file"
#: An image whose stored bytes do not open as one; the refusal is a
#: ``CodedHTTPException`` with this ``code``.
UNREADABLE_IMAGE = "unreadable_image"
#: A video whose stored bytes hold no movie, refused the same way.
UNREADABLE_VIDEO = "unreadable_video"

_MIME_MAX = 100
_UUID_NS = uuid5(NAMESPACE_URL, "https://postory.io/analytics/media-upload")


def tag_refusal(exc, code: str):
    """Name a plain ``HTTPException`` refusal for the upload events; returns it."""
    try:
        exc.refusal_code = code
    except Exception:  # an exception type that refuses attributes: unnamed
        pass
    return exc


def refusal_code(exc: BaseException) -> str:
    """``"<status>:<code>"`` for a refusal, ``"<status>"`` when it carries no
    code; an exception that is no HTTP refusal at all reads ``"500"``."""
    status = getattr(exc, "status_code", None) or getattr(exc, "http_status", None) or 500
    code = getattr(exc, "refusal_code", None) or getattr(exc, "code", None)
    if code is None:
        detail = getattr(exc, "detail", None)
        if isinstance(detail, dict):
            code = detail.get("code")
    return f"{status}:{code}" if isinstance(code, str) and code else str(status)


def media_type_of(mime_type: Optional[str]) -> str:
    """image | video | other, from the MIME family alone (never raises)."""
    family = (mime_type or "").split("/", 1)[0].lower()
    return family if family in ("image", "video") else "other"


def _event_uuid(upload_id, *parts: str) -> Optional[UUID]:
    """Deterministic per upload and outcome: a replay collapses in Analytics."""
    if upload_id is None:
        return None
    return uuid5(_UUID_NS, ":".join([str(upload_id), *parts]))


def requested(
    *,
    user_id,
    surface: str,
    mime_type: Optional[str],
    size_bytes: Optional[int],
    outcome: str,
    refusal: Optional[BaseException] = None,
    upload_id=None,
) -> None:
    """``media_upload_requested`` — one presign request's outcome."""
    try:
        code = refusal_code(refusal) if refusal is not None else None
        capture(
            distinct_id=user_id,
            event="media_upload_requested",
            properties={
                "surface": surface,
                "media_type": media_type_of(mime_type),
                "mime_type": (mime_type or "")[:_MIME_MAX] or None,
                "size_bytes": size_bytes,
                "outcome": outcome,
                "refusal_code": code,
                "upload_id": upload_id,
            },
            uuid=_event_uuid(upload_id, "media_upload_requested"),
        )
    except Exception:
        logger.debug("media_upload_requested capture failed", exc_info=True)


def attempt_row(db, model, upload_id, user_id):
    """The upload's row after its confirm raised, or None — never raises. The
    failed request's uncommitted work is rolled back first: it is discarded
    when the session closes anyway."""
    try:
        db.rollback()
        return db.query(model).filter(model.id == upload_id, model.user_id == user_id).first()
    except Exception:
        logger.debug("upload row unreadable for %s", upload_id, exc_info=True)
        return None


def _duration_ms(created_at: Optional[datetime]) -> Optional[int]:
    if created_at is None:
        return None
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    return max(0, int((datetime.now(timezone.utc) - created_at).total_seconds() * 1000))


def confirmed(
    *,
    user_id,
    surface: str,
    upload_id,
    outcome: str,
    row: Any = None,
    failure: Optional[BaseException] = None,
    media_type: Optional[str] = None,
    duplicate: bool = False,
) -> None:
    """``media_upload_confirmed`` — one confirm's outcome. ``row`` (the upload's
    row, when readable) gives the type, the size (R2's on success) and the
    time since the presign. ``duplicate``: the bytes were already in the
    library, so the confirm answered with that file (still ``ok``)."""
    try:
        code = refusal_code(failure) if failure is not None else None
        kind = media_type or getattr(row, "media_type", None) or media_type_of(getattr(row, "mime_type", None))
        capture(
            distinct_id=user_id,
            event="media_upload_confirmed",
            properties={
                "surface": surface,
                "media_type": kind if kind in ("image", "video") else "other",
                "upload_id": upload_id,
                "outcome": outcome,
                "failure_code": code,
                "size_bytes": getattr(row, "file_size", None),
                "duration_ms": _duration_ms(getattr(row, "created_at", None)),
                "duplicate": duplicate,
            },
            uuid=_event_uuid(upload_id, "media_upload_confirmed", outcome, code or ""),
        )
    except Exception:
        logger.debug("media_upload_confirmed capture failed", exc_info=True)
