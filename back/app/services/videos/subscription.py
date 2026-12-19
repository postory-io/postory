"""A video made on a local subscription: the bridge's ``/video`` job in OpenRouter's place, through the
``services/llm/local_ai`` facade (``bridge.video_start/status/result/ack``).

``pipeline`` and ``recovery`` dispatch here by the row's own model id (``local_ai_contracts.SUBSCRIPTION_VIDEO_MODELS``,
no column of its own): a subscription row never reaches ``videos.generate``'s OpenRouter calls, and an API row never
reaches the bridge. Each call binds the user's stored opt-in (``local_ai_access.permissions``): a worker has no
request of theirs. A provider switched off, or the adapter absent, refuses with the typed error, never an API
fallback.

Every refusal is a :class:`~app.services.videos.generate.VideoFailure` with the row's code
(``local_ai_contracts.VIDEO_FAILURES``): ``subscription_logged_out`` · ``subscription_limited`` ·
``subscription_unavailable`` · ``subscription_lost`` (the bridge restarted and no longer holds the job: the row
fails, never regenerated); any other refusal of the bridge's is ``provider_failed``. A status or result read the
bridge did not answer is ``provider_error``, read again at the next poll (inside the row's deadline). The clip's
cost is 0; the finished clip stays on the bridge, readable again, until :func:`ack` after the durable settle.
"""

from __future__ import annotations

import base64
import io
import logging
from contextlib import contextmanager
from decimal import Decimal
from typing import Optional, Sequence

from sqlalchemy.orm import Session

from app.services.llm.local_ai_contracts import VIDEO_FAILURES, provider_of_video
from app.services.videos.generate import COMPLETED, FAILED, IN_PROGRESS, MAX_VIDEO_BYTES, JobStatus, VideoFailure

logger = logging.getLogger(__name__)

#: A refusal the bridge gives no code of ours for (``bad_request``, ``failed``).
OTHER_FAILURE = "provider_failed"


def provider_of(model_id: Optional[str]) -> Optional[str]:
    """The subscription that makes a row of ``model_id``; None for an API model (OpenRouter)."""
    return provider_of_video(model_id)


def preferences(db: Session, user_id):
    """The user's stored settings, whose ``local_subscriptions`` opt-in the calls bind."""
    from app.models.user import User

    return db.query(User.agent_preferences).filter(User.id == user_id).scalar()


@contextmanager
def scope(stored_preferences, model_id: Optional[str]):
    """A row's own work (the submit's prompt writer and skill router): the user's stored opt-in and the source its
    model runs on (``local_ai_contracts.source_of``) — a subscription row's helpers on that subscription, an API row's
    on the API, whatever the caller's context."""
    from app.services.llm import local_ai
    from app.services.llm.local_ai_access import permissions
    from app.services.llm.local_ai_contracts import source_of

    with permissions(stored_preferences), local_ai.source(source_of(model_id)):
        yield


def failure_code(exc: BaseException) -> str:
    """The row's code for a subscription refusal (a ``SourceValidationError``: the provider switched off)."""
    from app.services.llm.local_ai import SourceValidationError

    if isinstance(exc, SourceValidationError):
        return VIDEO_FAILURES["unavailable"]
    return VIDEO_FAILURES.get(getattr(exc, "code", None), OTHER_FAILURE)


def _bound(stored_preferences):
    from app.services.llm.local_ai_access import permissions

    return permissions(stored_preferences)


def _image(data_url: str) -> tuple[str, bytes]:
    """A frame's or a reference photo's data URL as the bridge's ``(mime, bytes)``."""
    head, _, data = data_url.partition(",")
    return head.removeprefix("data:").split(";")[0] or "image/jpeg", base64.b64decode(data)


def start(provider: str, stored_preferences, *, prompt: str, aspect: str, seconds: int,
          frames: Sequence[tuple[str, str]] = (), photos: Sequence[str] = (), timeout: int) -> str:
    """Start the clip on ``provider``'s subscription: its bridge job id. ``frames``: ``(frame_type, data URL)``, the
    start frame first; ``photos``: reference photos' data URLs — both the bridge's ``images``, in that order;
    ``timeout``: the bridge's own deadline (the model's ``timeout_s``)."""
    from app.services.llm import local_ai

    images = [_image(url) for _, url in frames] + [_image(url) for url in photos]
    try:
        with _bound(stored_preferences):
            return local_ai.start_video(provider, prompt, aspect, int(seconds), images, int(timeout),
                                        start_frame=bool(frames))
    except (local_ai.SourceValidationError, local_ai.SubscriptionError) as exc:
        code = failure_code(exc)
        logger.warning("[LOCAL_AI] video on the %s subscription not started: %s", provider, code)
        raise VideoFailure(code) from None


def status(provider: str, job_id: str, stored_preferences) -> JobStatus:
    """The job's state now as :class:`JobStatus` (cost 0 when done; ``code`` its failure). A job the bridge no
    longer holds is failed ``subscription_lost``; a provider switched off since, ``subscription_unavailable``; a read
    the bridge did not answer raises ``VideoFailure("provider_error")`` (read again)."""
    from app.services.llm import local_ai

    try:
        with _bound(stored_preferences):
            read = local_ai.video_status(provider, job_id)
    except local_ai.SourceValidationError as exc:
        return JobStatus(FAILED, str(exc), None, None, code=failure_code(exc))
    except local_ai.SubscriptionError as exc:
        if exc.code == local_ai.LOST:
            return JobStatus(FAILED, exc.detail, None, None, code=failure_code(exc))
        raise VideoFailure("provider_error") from None
    if read["state"] == "done":
        return JobStatus(COMPLETED, None, Decimal("0"), None)
    if read["state"] == "failed":
        error = read.get("error")
        return JobStatus(FAILED, getattr(error, "detail", None), None, None,
                         code=failure_code(error) if error is not None else OTHER_FAILURE)
    return JobStatus(IN_PROGRESS, None, None, None)


def download(provider: str, job_id: str, dest_path: str, stored_preferences, max_bytes: int = MAX_VIDEO_BYTES,
             sound: bool = True) -> int:
    """The finished clip into ``dest_path``: the bytes written. It stays on the bridge (read again by the next
    finalize) until :func:`ack`. ``subscription_lost`` when the bridge no longer holds it; ``provider_error`` (tried
    again at the next poll) when it did not answer; ``video_too_large`` past ``max_bytes``. A clip asked without
    ``sound`` loses its sound track here (:func:`_silenced`): the subscription's model always makes sound."""
    from app.services.llm import local_ai

    try:
        with _bound(stored_preferences):
            data = local_ai.video_result(provider, job_id)
    except local_ai.SourceValidationError as exc:
        raise VideoFailure(failure_code(exc)) from None
    except local_ai.SubscriptionError as exc:
        raise VideoFailure(failure_code(exc) if exc.code == local_ai.LOST else "provider_error") from None
    if not data:
        raise VideoFailure("provider_error")
    if len(data) > max_bytes:
        raise VideoFailure("video_too_large")
    if not sound:
        data = _silenced(data, job_id)
    with open(dest_path, "wb") as out:
        out.write(data)
    return len(data)


def _silenced(data: bytes, job_id: str) -> bytes:
    """The clip without its sound track, re-muxed, never re-encoded (Grok Imagine has no sound-off switch: its tools
    take none). A file we cannot rewrite fails the clip (``provider_failed``, 0 credits): a clip asked
    without sound is never stored with it."""
    from app.services.video_container import VideoContainerError, drop_audio

    src, dst = io.BytesIO(data), io.BytesIO()
    try:
        return dst.getvalue() if drop_audio(src, dst, len(data)) else data
    except VideoContainerError:
        logger.error("[LOCAL_AI] video job %s: its sound track could not be removed; the clip fails", job_id,
                     exc_info=True)
        raise VideoFailure(OTHER_FAILURE) from None


def ack(provider: str, job_id: str, stored_preferences) -> None:
    """The bridge forgets the job (after the clip is stored for good, or the row closed: a running one is
    cancelled). Never raises: a job left unacknowledged expires on the bridge."""
    from app.services.llm import local_ai

    try:
        with _bound(stored_preferences):
            local_ai.ack_video(provider, job_id)
    except Exception:  # noqa: BLE001 - the bridge drops it after its keep time
        logger.warning("[LOCAL_AI] video job %s on the %s subscription not acknowledged", job_id, provider,
                       exc_info=True)
