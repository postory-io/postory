"""What each webhook event carries in ``data`` — the one structured source:
the public OpenAPI document publishes these models under ``webhooks``
(``api/routes/v1/webhooks.py``) and ``/docs/api`` renders them from there.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

#: YouTube's data is under Google's limited-use policy (privacy §14k).
_NULL_FOR_YOUTUBE = "Always null for a YouTube account."


class WebhookAccount(BaseModel):
    connection_id: str
    platform: str
    handle: Optional[str] = Field(
        None, description=f"The account's handle. {_NULL_FOR_YOUTUBE}"
    )


class WebhookDeliveryRef(BaseModel):
    id: str
    #: ``scheduled`` (a queued delivery) or ``now`` (Publish now).
    kind: Literal["scheduled", "now"]


#: The same two facts on every ``post.*`` event, so an alert or a log row reads without a second call.
_POST_TEXT = "The start of the post's text for this account (its first part, up to 280 characters)."
_POST_URL = "The post in Postory, on your calendar's list."


class PostPublishedData(BaseModel):
    post_id: str
    post_text: Optional[str] = Field(None, description=_POST_TEXT)
    post_url: Optional[str] = Field(None, description=_POST_URL)
    delivery: WebhookDeliveryRef
    account: WebhookAccount
    permalink: Optional[str] = Field(
        None, description=f"The published post's link. {_NULL_FOR_YOUTUBE}"
    )
    published_parts: int


class PostFailedData(BaseModel):
    post_id: str
    post_text: Optional[str] = Field(None, description=_POST_TEXT)
    post_url: Optional[str] = Field(None, description=_POST_URL)
    delivery: WebhookDeliveryRef
    account: WebhookAccount
    #: A fixed code (``auth``, ``credits_exhausted``, ``retries_exhausted``, …).
    failure_code: Optional[str] = None
    failure_message: Optional[str] = Field(
        None, description="Why it failed, in words a person can act on."
    )
    #: Parts that did go out before the failure (a thread can fail midway).
    published_parts: int


class PostScheduledData(BaseModel):
    post_id: str
    post_text: Optional[str] = Field(None, description=_POST_TEXT)
    post_url: Optional[str] = Field(None, description=_POST_URL)
    delivery: WebhookDeliveryRef
    account: WebhookAccount
    scheduled_at: str
    #: ``auto`` (Postory publishes) or ``reminder``.
    mode: str
    #: ``web`` | ``api`` | ``mcp`` | ``repeat`` …
    created_via: Optional[str] = None


class ReplyAuthor(BaseModel):
    username: Optional[str] = None
    display_name: Optional[str] = None


class ReplyReceivedData(BaseModel):
    account: WebhookAccount
    reply_id: str
    text: Optional[str] = None
    author: ReplyAuthor
    posted_at: Optional[str] = None
    permalink: Optional[str] = None
    #: The post or reply of yours it answers.
    parent_post_id: str


class ImportCompletedData(BaseModel):
    run_id: str
    account: Optional[WebhookAccount] = None
    kind: str
    mode: Optional[str] = None
    #: ``completed`` | ``partial`` | ``failed`` | ``cancelled``.
    status: str
    new_posts: int
    new_replies: int
    new_received_replies: int
    error_code: Optional[str] = None


class WebhookTestData(BaseModel):
    endpoint_id: str
    message: str
