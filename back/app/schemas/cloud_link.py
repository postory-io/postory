"""This copy's link to Postory Cloud (``services/cloud_link``)."""

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class CloudKey(BaseModel):
    key: str = Field(min_length=8, max_length=200)


class CloudChoices(BaseModel):
    use_ai: Optional[bool] = None
    sync_content: Optional[bool] = None


class CloudAccount(BaseModel):
    id: str
    platform: str
    username: Optional[str] = None
    name: Optional[str] = None
    #: ``needs_reconnect``, ``paused`` or ``connected_here`` (this copy has the account itself).
    problem: Optional[str] = None


class CloudRefusal(BaseModel):
    kind: str
    id: str
    title: Optional[str] = None
    code: Optional[str] = None
    message: Optional[str] = None


class CloudLinkView(BaseModel):
    linked: bool
    url: str
    from_env: bool = False
    #: POSTORY_CLOUD_KEY is set on the server: it links the owner, and no one links by hand.
    key_in_settings: bool = False
    #: The account as Postory Cloud describes it: email, plan, credits, what its AI may do, its networks.
    account: Optional[dict[str, Any]] = None
    accounts: list[CloudAccount] = []
    use_ai: bool = False
    #: The AI of the whole copy is its owner's choice; the server's own OpenRouter key goes before the cloud's.
    ai_choice: bool = False
    own_ai_key: bool = False
    sync_content: bool = False
    linked_at: Optional[datetime] = None
    synced_at: Optional[datetime] = None
    #: Content sync is on and what both sides hold is not all read yet.
    catching_up: bool = False
    error: Optional[str] = None
    error_at: Optional[datetime] = None
    #: Records the cloud did not take, and the newest of them with why.
    refused_count: int = 0
    refused: list[CloudRefusal] = []
