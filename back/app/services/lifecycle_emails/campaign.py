"""What a letter is: its template, its words, and the preference that mutes it."""

from dataclasses import dataclass

CATEGORY_PRODUCT_ALERTS = "product_alerts"

CATEGORY_PREF_FIELD = {CATEGORY_PRODUCT_ALERTS: "product_alerts_enabled"}


@dataclass(frozen=True)
class Campaign:
    key: str
    category: str
    subject: str
    template: str
    cta_path: str = "/app"
    cta_label: str = "Open Postory"
    preheader: str = ""
