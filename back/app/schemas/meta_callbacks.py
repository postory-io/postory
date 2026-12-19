"""Answers to Meta's deauthorize and data-deletion callbacks (api/routes/meta_callbacks.py)."""

from typing import Literal

from pydantic import BaseModel


class MetaDeauthorizeResponse(BaseModel):
    ok: bool = True


class MetaDataDeletionResponse(BaseModel):
    """The shape Meta's Data Deletion Request Callback requires."""

    url: str
    confirmation_code: str


class MetaDataDeletionStatusResponse(BaseModel):
    """What the /data-deletion page shows for a confirmation code."""

    status: Literal["processed", "unknown"]
