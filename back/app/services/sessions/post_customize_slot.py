"""Reserve a Customize chat slot before creating its project or media shadow."""

from uuid import uuid4

from app.services.coded_http_error import CHAT_LIMIT_REACHED, CodedHTTPException, GENERATION_IN_PROGRESS
from app.services.sessions.chat import reclaim_stale_slots
from app.services.sessions.errors import ChatAlreadyGenerating, ChatLimitReached
from app.services.task_redis import CHAT_MAX_CONCURRENT, acquire_user_task_reason


def chat_limit_error() -> CodedHTTPException:
    """The chat's busy answer (also when the turn queue is full)."""
    return CodedHTTPException(
        status_code=409,
        detail=f"Limit of {CHAT_MAX_CONCURRENT} concurrent chats reached. Please wait for one to finish.",
        code=CHAT_LIMIT_REACHED,
        fields={"limit": CHAT_MAX_CONCURRENT},
    )


def reserve_customize_slot(user_id, session_id: str) -> str:
    owner = str(user_id)
    try:
        reclaim_stale_slots(user_id, session_id)
    except ChatLimitReached as exc:
        raise chat_limit_error() from exc
    except ChatAlreadyGenerating as exc:
        raise CodedHTTPException(status_code=409, detail="Generation in progress. Try again when it finishes.", code=GENERATION_IN_PROGRESS) from exc

    run_token = f"sync:{uuid4()}"
    reason = acquire_user_task_reason(owner, session_id, run_token)
    if reason == 1:
        return run_token
    if reason == -5:
        raise chat_limit_error()
    raise CodedHTTPException(status_code=409, detail="Generation in progress. Try again when it finishes.", code=GENERATION_IN_PROGRESS)
