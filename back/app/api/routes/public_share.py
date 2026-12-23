"""The public read of a shared post preview: ``GET /api/public/share/{token}``.

No login: the token (192 random bits, ``services/post_share_links.py``) is the
capability. Unknown, revoked or hidden all answer one 404. The response model
is declared field by field so nothing private can ride along; ``noindex`` and
``no-store`` on every answer (a revoke takes effect at once, and no search
engine keeps a copy).
"""

from __future__ import annotations

from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.middleware.rate_limit import limiter
from app.schemas.public_post import PublicPostLook
from app.services import post_share_links as service

router = APIRouter(prefix="/public/share", tags=["Public share"])

DbSession = Annotated[Session, Depends(get_db)]


class SharedMedia(BaseModel):
    url: str
    media_type: str
    mime_type: str
    width: Optional[int] = None
    height: Optional[int] = None
    duration_seconds: Optional[float] = None


class SharedPart(BaseModel):
    kind: Literal["thread", "finisher", "comment"]
    text: str
    media: list[SharedMedia]


class SharedAccount(PublicPostLook):
    platform: Optional[str] = None
    handle: Optional[str] = None
    display_name: Optional[str] = None
    avatar_url: Optional[str] = None
    verified_type: Optional[str] = None
    parts: list[SharedPart]


class SharedPostPreview(BaseModel):
    accounts: list[SharedAccount]


_HEADERS = {"X-Robots-Tag": "noindex, nofollow", "Cache-Control": "no-store"}


@router.get("/{token}", response_model=SharedPostPreview)
# A fixed scope: slowapi keys a plain limit on the path, so each token had its own bucket.
@limiter.shared_limit("60/minute", scope="public_share_view")
def get_shared_post(request: Request, response: Response, token: str, db: DbSession) -> SharedPostPreview:
    """A shared post's preview: each account's version, its parts, comment and media."""
    preview = service.resolve(db, token)
    if preview is None:
        raise HTTPException(status_code=404, detail="Not found", headers=_HEADERS)
    response.headers.update(_HEADERS)
    return SharedPostPreview(**preview)
