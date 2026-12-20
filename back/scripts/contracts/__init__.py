"""The per-family contract extractors behind ``scripts/dump_contracts.py``.

One module per file written to ``back/contracts/``, plus the shared AST index
(``_index``), literal resolver (``_resolver``) and helpers (``_support``) they
run on. ``EXTRACTORS`` is the registry the entrypoint iterates.
"""

from __future__ import annotations

from app.edition import CLOUD

from .analytics_events import analytics_events
from .limit_error_codes import limit_error_codes
from .networks import networks
from .notification_types import notification_types
from .open_routes import open_routes
from .post_label_colors import post_label_colors
from .status_enums import status_enums

EXTRACTORS = {
    "limit_error_codes": limit_error_codes,
    "status_enums": status_enums,
    "analytics_events": analytics_events,
    "notification_types": notification_types,
    "networks": networks,
    "post_label_colors": post_label_colors,
    "open_routes": open_routes,
}

if CLOUD:
    from .ab_experiments import ab_experiments
    from .email_campaigns import email_campaigns
    from .plan_limit_metrics import plan_limit_metrics

    EXTRACTORS |= {
        "ab_experiments": ab_experiments,
        "email_campaigns": email_campaigns,
        "plan_limit_metrics": plan_limit_metrics,
    }
