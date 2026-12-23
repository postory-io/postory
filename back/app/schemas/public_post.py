"""How an account's post looks on its network, in the public answers (``/p/``, ``/r/``, ``/share/``).

Anyone with the link reads it: every field is declared here and filled by
``services/post_public_look``, never from a stored settings map.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel


class PublicPostType(BaseModel):
    """The kind of post it goes out as (a story, a reel…) and how that is drawn."""

    kind: str
    label: str
    caption: bool = True
    comments: bool = True
    frame: Literal["auto", "vertical"] = "auto"
    image_aspect: Optional[tuple[float, float]] = None


class PublicPostSettings(BaseModel):
    """What the network prints on the post itself."""

    title: Optional[str] = None
    privacy_status: Optional[str] = None
    has_paid_product_placement: Optional[bool] = None
    visibility: Optional[str] = None
    spoiler_text: Optional[str] = None
    call_to_action: Optional[str] = None
    event_title: Optional[str] = None
    event_start: Optional[str] = None
    event_end: Optional[str] = None
    offer_coupon_code: Optional[str] = None
    offer_terms: Optional[str] = None
    #: The site a Pin or an offer leads to, never the whole address.
    link_domain: Optional[str] = None


class PublicPostLook(BaseModel):
    #: What stands before the handle: "@", or "" where it is a name (a LinkedIn member).
    handle_prefix: str = "@"
    #: None on a copy made before these were kept: the card draws the post plain.
    post_type: Optional[PublicPostType] = None
    settings: Optional[PublicPostSettings] = None
    #: A YouTube video's own cover.
    cover_url: Optional[str] = None
