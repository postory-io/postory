"""Tool connector schemas. No response model has a field that
could hold a secret: tokens, API keys and client secrets have no place in them."""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

Policy = Literal["always", "ask", "off"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ToolConnectorCustomRequest(_Strict):
    name: Optional[str] = Field(None, max_length=80)
    url: str = Field(..., max_length=2048)
    #: Sent to the server as ``Authorization: Bearer <api_key>``; stored encrypted, never shown again.
    api_key: Optional[str] = Field(None, max_length=4096)


class ToolConnectorStartConnectionRequest(_Strict):
    """A catalog ``slug``, or ``custom`` with its server."""

    slug: Optional[str] = Field(None, max_length=32)
    #: The key of a catalog connector whose ``auth`` is ``api_key`` (MiniMax); stored encrypted, never shown again.
    api_key: Optional[str] = Field(None, max_length=4096)
    custom: Optional[ToolConnectorCustomRequest] = None


class ToolConnectorCompleteOAuthRequest(_Strict):
    code: str = Field(..., min_length=1, max_length=4096)
    state: str = Field(..., min_length=1, max_length=512)
    iss: Optional[str] = Field(None, max_length=2048)


class ToolConnectorUpdateConnectionRequest(_Strict):
    enabled: Optional[bool] = None
    #: Tool name → policy, for the tools named only.
    policies: Optional[dict[str, Policy]] = None


class ToolConnectorToolView(BaseModel):
    name: str
    description: str
    read_only: bool
    destructive: bool
    policy: Optional[Policy] = None
    hash: Optional[str] = None


class ToolConnectorToolDetail(ToolConnectorToolView):
    """A tool with what steers a model: its input schema and annotations as indented
    JSON text, each cut to 8 KB (``*_truncated`` says it was cut)."""

    input_schema_json: str
    input_schema_truncated: bool
    annotations_json: str
    annotations_truncated: bool


class ToolConnectorReviewView(BaseModel):
    added: list[str]
    removed: list[str]
    changed: list[str]


class ToolConnectorFieldChange(BaseModel):
    """One changed field of a tool: ``description`` as text; ``input_schema`` and
    ``annotations`` as JSON text cut to 8 KB."""

    field: Literal["description", "input_schema", "annotations"]
    old: str
    new: str
    old_truncated: bool
    new_truncated: bool


class ToolConnectorToolChange(BaseModel):
    name: str
    fields: list[ToolConnectorFieldChange]


class ToolConnectorReviewDetail(ToolConnectorReviewView):
    #: Each ``changed`` tool's changed fields, old and new.
    changes: list[ToolConnectorToolChange]


class ToolConnectorConnectionView(BaseModel):
    id: str
    provider_slug: str
    name: str
    # The ``@slug`` a chat message names it by (the composer's ``@`` picker inserts it): the catalog slug, a
    # custom one's name as a slug, chosen once at connect, unique in the user's @ namespace (``services/at_namespace``).
    chat_slug: str
    server_url: str
    status: Literal["connected", "reconnect", "review", "error"]
    enabled: bool
    auth_kind: Literal["oauth", "api_key", "none"]
    registration_method: Optional[str] = None
    tools: list[ToolConnectorToolView]
    review: Optional[ToolConnectorReviewView] = None
    pending_tools: Optional[list[ToolConnectorToolView]] = None
    last_error_code: Optional[str] = None
    tools_checked_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class ToolConnectorConnectionDetail(ToolConnectorConnectionView):
    """One connection with its tools' schemas and annotations, and the review's changes."""

    tools: list[ToolConnectorToolDetail]
    review: Optional[ToolConnectorReviewDetail] = None
    pending_tools: Optional[list[ToolConnectorToolDetail]] = None


class ToolConnectorConnectionsResponse(BaseModel):
    connections: list[ToolConnectorConnectionView]
    limit: int


class ToolConnectorCatalogEntryView(BaseModel):
    slug: str
    name: str
    description: str
    server_url: str
    logo: str
    #: ``oauth``: the service's sign-in page; ``api_key``: the user pastes a key from ``key_url``.
    auth: Literal["oauth", "api_key"] = "oauth"
    key_url: Optional[str] = None
    connection_id: Optional[str] = None
    status: Optional[str] = None


class ToolConnectorCatalogResponse(BaseModel):
    entries: list[ToolConnectorCatalogEntryView]


class ToolConnectorStartConnectionResponse(BaseModel):
    """``authorize``: open ``authorize_url`` in the browser; ``connected``: done."""

    status: Literal["authorize", "connected"]
    authorize_url: Optional[str] = None
    connection: Optional[ToolConnectorConnectionView] = None


class ToolConnectorActivityItem(BaseModel):
    type: Literal["call", "event"]
    id: str
    connection_id: Optional[str] = None
    connection_name: Optional[str] = None
    tool: Optional[str] = None
    kind: str
    decision: Optional[str] = None
    status: Optional[str] = None
    duration_ms: Optional[int] = None
    error_code: Optional[str] = None
    detail: Optional[str] = None
    created_at: datetime


class ToolConnectorActivityResponse(BaseModel):
    items: list[ToolConnectorActivityItem]
    next_offset: Optional[int] = None
