"""Product analytics: the open edition sends none.

The product's code names its events through here in every edition; a hosted edition
lays its own sender over this file.
"""

from __future__ import annotations

from typing import Any, Optional


def enabled() -> bool:
    return False


def warm() -> None:
    return None


def capture(*, distinct_id, event: str, properties: Optional[dict[str, Any]] = None, **_when) -> None:
    return None


def send(*, distinct_id: str, event: str, properties: dict[str, Any]) -> None:
    return None


def with_internal_flag(distinct_id, properties: dict[str, Any]) -> dict[str, Any]:
    return properties


def generation_surface(source: Optional[str], target: str, *, chat: bool = False) -> str:
    return "unknown"


def generation_output_properties(row) -> dict[str, Any]:
    return {}
