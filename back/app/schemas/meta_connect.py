"""Meta connect (Instagram both ways, Facebook Pages): auth URL, callback, page/account pick.

The routes are ``api/routes/connectors_meta.py``; the flow is
``services/connectors/meta_oauth.py`` and ``meta_connect.py``.
"""

from typing import Annotated, Literal, Optional, Union

from pydantic import BaseModel, Field

from app.schemas.connectors import ConnectorResponse

#: How an Instagram account connects: Instagram Login (no Page) or through its Facebook Page.
InstagramVariant = Literal["instagram_login", "facebook_login"]
MetaNetwork = Literal["instagram", "facebook"]


class MetaAuthUrlResponse(BaseModel):
    """The Meta authorize URL and its single-use state."""

    auth_url: str
    state: str


class MetaCallbackRequest(BaseModel):
    """The code and state Meta sent to the callback page."""

    code: str = Field(min_length=1)
    state: str = Field(min_length=1)
    entry_point: Optional[str] = None


class MetaCandidate(BaseModel):
    """A Page (network ``facebook``) or an Instagram account behind a Page."""

    id: str
    kind: Literal["page", "instagram"]
    name: Optional[str] = None
    username: Optional[str] = None
    picture_url: Optional[str] = None
    #: The Page an Instagram account is linked to.
    page_name: Optional[str] = None
    #: This user already has it connected: picking it again reconnects it.
    already_connected: bool = False


class MetaCallbackConnected(BaseModel):
    """The account is connected (Instagram Login, or the only candidate)."""

    status: Literal["connected"]
    connections: list[ConnectorResponse]


class MetaCallbackSelect(BaseModel):
    """The user picks which candidates to connect (``POST /meta/select``)."""

    status: Literal["select"]
    #: Null when there is nothing to pick (``empty_reason`` says why).
    grant_id: Optional[str] = None
    network: MetaNetwork
    candidates: list[MetaCandidate]
    empty_reason: Optional[Literal["no_pages", "no_instagram_linked"]] = None


MetaCallbackResponse = Annotated[
    Union[MetaCallbackConnected, MetaCallbackSelect], Field(discriminator="status")
]


class MetaSelectRequest(BaseModel):
    """The candidates to connect from a callback's grant."""

    grant_id: str = Field(min_length=1)
    ids: list[str] = Field(min_length=1, max_length=100)


class MetaSelectResponse(BaseModel):
    connections: list[ConnectorResponse]
