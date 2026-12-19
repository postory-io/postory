"""Mastodon connect: the routes are ``api/routes/connectors_mastodon.py``,
the flow ``services/mastodon/oauth.py``."""

from typing import Optional

from pydantic import BaseModel, Field


class MastodonAuthUrlRequest(BaseModel):
    """The server the user signs in on: a host, a URL or an address
    (``@user@server``); empty: ``mastodon.social``."""

    instance: Optional[str] = Field(None, max_length=255)


class MastodonAuthUrlResponse(BaseModel):
    """The server's authorize URL, its single-use state and the server's host."""

    auth_url: str
    state: str
    instance: str


class MastodonCallbackRequest(BaseModel):
    """The code and state the server sent to the callback page."""

    code: str = Field(min_length=1)
    state: str = Field(min_length=1)
    entry_point: Optional[str] = None
