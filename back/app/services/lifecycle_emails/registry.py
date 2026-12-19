"""The letters of this edition: something the user asked for did not happen."""

from app.services.lifecycle_emails.campaign import (
    CATEGORY_PREF_FIELD,
    CATEGORY_PRODUCT_ALERTS,
    Campaign,
)

CAMPAIGNS = (
    Campaign(
        key="publish_failed",
        category=CATEGORY_PRODUCT_ALERTS,
        subject="Your post didn't go out",
        preheader="Here's why it didn't go out, and what to do next.",
        template="campaigns/publish_failed.html.j2",
    ),
    Campaign(
        key="connection_auth_expired",
        category=CATEGORY_PRODUCT_ALERTS,
        subject="Reconnect your account to Postory",
        preheader="The account authorization expired or was revoked.",
        template="campaigns/connection_auth_expired.html.j2",
        cta_path="/accounts",
        cta_label="Reconnect account",
    ),
)
CAMPAIGNS_BY_KEY = {campaign.key: campaign for campaign in CAMPAIGNS}

__all__ = ["CAMPAIGNS", "CAMPAIGNS_BY_KEY", "CATEGORY_PREF_FIELD", "Campaign"]
