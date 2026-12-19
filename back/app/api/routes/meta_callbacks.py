"""Meta's Deauthorize Callback and Data Deletion Request URLs (public, signed).

Meta posts form-encoded ``signed_request`` here for every Meta product Postory
runs (Threads, Instagram Login, Facebook Login). The signature is the only
control: a request no configured app secret signs is a 400 and touches nothing.
"""

import logging
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.meta_callbacks import (
    MetaDataDeletionResponse,
    MetaDataDeletionStatusResponse,
    MetaDeauthorizeResponse,
)
from app.services.connectors import (
    InvalidSignedRequest,
    configured_secrets,
    deauthorize_meta_account,
    delete_meta_account_data,
    meta_deletion_code,
    meta_deletion_status,
    meta_deletion_status_url,
    parse_signed_request,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/meta", tags=["meta-callbacks"])

DbSession = Annotated[Session, Depends(get_db)]
SignedRequest = Annotated[str | None, Form()]


def _verified(signed_request: str | None) -> tuple[dict, dict[str, str]]:
    secrets = configured_secrets()
    try:
        return parse_signed_request(signed_request or "", secrets), secrets
    except InvalidSignedRequest as exc:
        # The reason only: the request itself may carry an oauth_token.
        logger.warning("Meta callback refused: %s", exc)
        raise HTTPException(status_code=400, detail="Invalid signed_request") from exc


@router.post("/deauthorize", response_model=MetaDeauthorizeResponse)
def meta_deauthorize(db: DbSession, signed_request: SignedRequest = None):
    request, _ = _verified(signed_request)
    deauthorize_meta_account(db, request["product"], request["user_id"], request["issued_at"])
    return MetaDeauthorizeResponse()


@router.post("/data-deletion", response_model=MetaDataDeletionResponse)
async def meta_data_deletion(
    db: DbSession,
    background_tasks: BackgroundTasks,
    signed_request: SignedRequest = None,
):
    request, secrets = _verified(signed_request)
    product, user_id = request["product"], request["user_id"]
    await delete_meta_account_data(db, product, user_id, background_tasks, request["issued_at"])
    code = meta_deletion_code(
        secrets[product], product, user_id, request["issued_at"]
    )
    return MetaDataDeletionResponse(url=meta_deletion_status_url(code), confirmation_code=code)


@router.get("/data-deletion/status", response_model=MetaDataDeletionStatusResponse)
def meta_data_deletion_status(code: Annotated[str, Query(max_length=64)] = ""):
    """Whether ``code`` is one this server answered a deletion request with
    (the /data-deletion page Meta links a person to). Public: it reads no row
    and answers nothing but the word."""
    return MetaDataDeletionStatusResponse(status=meta_deletion_status(code))
