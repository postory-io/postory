"""Telegram headers and buttons for the notifications a sale writes (a plan, a payment, a balance).

This edition sells nothing and writes none of them; the cloud's copy of this module holds them.
"""

from __future__ import annotations

from typing import Any, Optional

ICON: dict[str, str] = {}
LABEL: dict[str, str] = {}
CTA_PATH: dict[str, str] = {}


def label_for(notif_type: str, data: Optional[dict[str, Any]]) -> Optional[str]:
    """A header the row's own data decides, else None."""
    return None
