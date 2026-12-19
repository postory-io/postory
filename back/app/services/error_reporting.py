"""Where unhandled errors go besides the log. The open edition keeps them in the log alone.

The cloud edition replaces this module with one that sends them to its error tracker.
"""

from typing import Any


def setup() -> None:
    """Attach the reporter to this process. Safe to call more than once."""


def enabled() -> bool:
    return False


def capture_exception(exception: BaseException, *, distinct_id: str, properties: dict[str, Any]) -> None:
    """Send one exception."""


def flush() -> None:
    """Send what is queued now."""


def shutdown() -> None:
    """Send what is queued and stop."""
