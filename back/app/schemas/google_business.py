"""Google Business Profile connect: callback, location pick (``api/routes/connectors_google_business.py``)."""

from typing import Annotated, Literal, Optional, Union

from pydantic import BaseModel, Field

from app.schemas.connectors import ConnectorResponse


class GoogleBusinessCandidate(BaseModel):
    """A business location the consent reaches."""

    #: The location's resource name, ``locations/{id}``.
    id: str
    name: str
    address: Optional[str] = None
    #: This user already has it connected: picking it again reconnects it.
    already_connected: bool = False


class GoogleBusinessConnected(BaseModel):
    """The one location is connected."""

    status: Literal["connected"]
    connections: list[ConnectorResponse]


class GoogleBusinessSelect(BaseModel):
    """The user picks the locations to connect (``POST /google_business/select``);
    no candidates (and no grant): the Google account manages no location."""

    status: Literal["select"]
    grant_id: Optional[str] = None
    candidates: list[GoogleBusinessCandidate]


GoogleBusinessCallbackResponse = Annotated[
    Union[GoogleBusinessConnected, GoogleBusinessSelect], Field(discriminator="status")
]


class GoogleBusinessSelectRequest(BaseModel):
    grant_id: str = Field(min_length=1)
    ids: list[str] = Field(min_length=1, max_length=100)


class GoogleBusinessSelectResponse(BaseModel):
    connections: list[ConnectorResponse]
