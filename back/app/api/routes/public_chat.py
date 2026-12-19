"""The public read of a shared chat: ``GET /api/public/chat/{token}``.

No login: the token (192 random bits, ``services/chat_share_links.py``) is the capability.
Unknown, revoked, deleted or a blocked owner all answer one 404. ``noindex`` and ``no-store``
on every answer: private again takes effect at once, and no search engine keeps a copy.
"""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response

from app.middleware.rate_limit import limiter
from app.schemas.shared_chat import SharedChatResponse
from app.services import chat_share_links, shared_chat_view
from app.services.loop_safe_locks import run_off_loop

router = APIRouter(prefix="/public/chat", tags=["Public share"])

_HEADERS = {"X-Robots-Tag": "noindex, nofollow", "Cache-Control": "no-store"}


def _found(token: str) -> Optional[tuple[UUID, str]]:
    """The chat behind the token. Its connection is back in the pool before the chat is read, which takes
    its own: a guest holding one while waiting for another could empty the pool for everyone."""
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        return chat_share_links.resolve(db, token)
    finally:
        db.close()


@router.get("/{token}", response_model=SharedChatResponse)
# A fixed scope: slowapi keys a plain limit on the path, so each token had its own bucket.
@limiter.shared_limit("60/minute", scope="public_chat_view")
async def get_shared_chat(request: Request, response: Response, token: str) -> SharedChatResponse:
    """A public chat: its messages, media and posts, read-only."""
    found = await run_off_loop(_found, token)
    chat = await shared_chat_view.read(*found) if found is not None else None
    if chat is None:
        raise HTTPException(status_code=404, detail="Not found", headers=_HEADERS)
    response.headers.update(_HEADERS)
    return chat
