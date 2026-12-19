"""Requests for materializing a Studio post media shadow."""

from pydantic import BaseModel


class CreateSessionShadowRequest(BaseModel):
    session_id: str
    session_post_id: str
