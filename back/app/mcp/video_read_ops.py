"""What ``read_video`` does: an uploaded video's words and look, for an AI app and ``/api/v1``.

The read, its price and its one charge a file are the chat's (``services/videos/notes.py``); this adds the caller's
write gate, the wait (:data:`WAIT_S`) and the answer. A video still being read answers ``pending``: the same call again
takes it up, and pays nothing more.
"""

from __future__ import annotations

import uuid

import anyio.to_thread

from app.mcp.errors import McpFailure
from app.edition_text import sold

#: How long one call waits: most clips take under ten seconds, an hour of video about a minute.
WAIT_S = 20.0


def _start(caller, asset_id: uuid.UUID):
    from app.database import SessionLocal
    from app.mcp.gates import require_writer
    from app.services.plan_limits import LimitExceeded
    from app.services.videos import notes
    from app.services.videos.read import VideoReadError

    with SessionLocal() as db:
        user = require_writer(db, caller)
        try:
            return notes.start(db, user, asset_id)
        except notes.VideoNotReadable as exc:
            raise McpFailure(
                exc.message, code=exc.code,
                **({"hint": "list_media_library lists the library's files and their ids.", "hint_id": "library_file_ids"}
                   if exc.code == notes.NOT_FOUND else {}),
            ) from exc
        except VideoReadError as exc:
            raise _failed() from exc
        except LimitExceeded as exc:
            if exc.code != "credit_limit" or getattr(exc, "cost", None) is None:
                raise
            from app.mcp.links import buy_url, credits_way, purchase_links_allowed

            raise McpFailure(
                f"Reading this video costs {exc.cost:g} credits and this Postory account has fewer left, so it was not "
                "read. " + (f"It works once the user {credits_way(user)} at buy_url." if purchase_links_allowed() else ""),
                code="credit_limit", credits_needed=exc.cost, credits_available=exc.balance, buy_url=buy_url(),
            ) from exc


def _failed() -> McpFailure:
    from app.services.videos import notes

    return McpFailure(notes.FAILED_LINE, code="video_read_failed")


async def read(caller, asset_id: uuid.UUID) -> dict:
    from app.services.videos import notes

    reading = await anyio.to_thread.run_sync(_start, caller, asset_id)
    reading = await notes.wait(caller.user_id, reading, WAIT_S)
    if reading.status == notes.FAILED:
        raise _failed()
    out = {"asset_id": str(asset_id), "status": reading.status, "seconds": round(reading.seconds, 1),
           "credits": reading.credits}
    if reading.status == notes.PENDING:
        return {**out, "note": f"Still being read. Call again with the same id in a few seconds{sold(': it is paid for once')}."}
    return {**out, "summary": reading.summary, "details": reading.details, "on_screen_text": reading.on_screen_text,
            "transcript": reading.transcript, "language": reading.language or None, "word_for_word": reading.verbatim}
