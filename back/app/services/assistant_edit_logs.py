"""Best-effort, seven-day semantic evidence for in-modal post edits.

Only a server-verified, still-owned Studio chat parent may hold text. The Formatter's
``formatter_project`` rows stay readable until retention takes them.
The parent lock and insert share one short transaction with the linked delete.
"""

import logging
from uuid import UUID

from sqlalchemy import text

from app.database import SessionLocal
from app.mcp.call_log import MAX_TEXT_CHARS
from app.models.assistant_edit_log import AssistantEditLog

logger = logging.getLogger(__name__)
CONTENT_COLUMNS = ("instruction", "selected_text", "post_before", "reply", "post_after")


def _bounded(value: str | None) -> tuple[str | None, bool]:
    if value is None:
        return None, False
    clean = value.replace("\x00", "�")
    return clean[:MAX_TEXT_CHARS], len(clean) > MAX_TEXT_CHARS


def clear_linked_content(db, *, user_id: UUID, ref_kind: str, ref_id: str) -> int:
    """Clear content in the caller's parent-delete transaction, preserving facts."""
    result = db.execute(
        text("""
            UPDATE assistant_edit_logs SET
              instruction = NULL, selected_text = NULL, post_before = NULL,
              reply = NULL, post_after = NULL, content_state = 'deleted'
            WHERE user_id = :user_id AND ref_kind = :ref_kind AND ref_id = :ref_id
              AND content_state = 'held'
        """),
        {"user_id": user_id, "ref_kind": ref_kind, "ref_id": ref_id},
    )
    return result.rowcount


def record_edit(
    *, request_id: UUID, user_id: UUID, caller: str, ref_id: str | None,
    outcome: str, instruction: str, selected_text: str | None,
    post_before: str, reply: str | None, post_after: str | None,
) -> None:
    """Write exactly one row after the model call; never affect the edit result.

    Call from a worker thread, because a parent lock can wait for a concurrent
    delete on the event loop. A missing/foreign/deleted ref gets metadata only.
    """
    db = None
    try:
        db = SessionLocal()
        # The chat card's Format (graph/format_post) keeps its chat as the ref, as the Studio modal does.
        kind = {"studio_modal": "studio_session", "chat_format": "studio_session"}.get(caller)
        eligible = False
        if kind == "studio_session" and ref_id:
            if db.execute(text("SELECT to_regclass('public.sessions')")).scalar():
                eligible = db.execute(
                    text("""SELECT 1 FROM sessions WHERE app_name = 'postory'
                         AND user_id = :user_id AND id = :ref_id
                         AND coalesce(state->>'surface', 'posts') = 'posts'
                         FOR KEY SHARE"""),
                    {"user_id": str(user_id), "ref_id": ref_id},
                ).first() is not None

        bounded = [_bounded(value) for value in (instruction, selected_text, post_before, reply, post_after)] if eligible else [(None, False)] * 5
        db.add(AssistantEditLog(
            request_id=request_id, user_id=user_id, caller=caller,
            ref_kind=kind if eligible else None,
            ref_id=ref_id if eligible else None,
            outcome=outcome,
            content_state="held" if eligible else "none",
            **dict(zip(CONTENT_COLUMNS, (item[0] for item in bounded))),
            truncated=any(item[1] for item in bounded),
        ))
        db.commit()
    except Exception:
        if db is not None:
            db.rollback()
        logger.error(
            "Failed to write assistant edit log (outcome=%s caller=%s)",
            outcome, caller, exc_info=True,
            extra={"failure_kind": "assistant_edit_log_write"},
        )
    finally:
        if db is not None:
            db.close()
