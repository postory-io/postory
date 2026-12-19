"""``client_review`` on a post or draft answer (S2-A): the state
of the post's latest client review, without its comments
(``services/post_review.summary``)."""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel


class ClientReviewSummary(BaseModel):
    #: ``expired`` and ``revoked`` are the link's; the rest the client's answer.
    status: Literal["waiting", "approved", "changes_requested", "expired", "revoked"]
    #: The draft differs from the snapshot the client reviewed.
    changed_since: bool
    decided_at: Optional[datetime] = None
