"""The ``analytics_events`` extractor from the "Contract extractors" section of
``scripts/dump_contracts.py``.
"""

from __future__ import annotations

from ._index import AppIndex
from ._resolver import LiteralResolver
from ._support import _kwarg


def analytics_events(index: AppIndex, resolver: LiteralResolver) -> list[str]:
    """Every product analytics event name the backend emits.

    Covers both entry points: ``app.services.analytics.capture`` (the sanctioned
    one) and the direct ``analytics_sdk.capture`` calls in the error/registration/
    Celery paths.
    """
    events: set[str] = set()
    for modname, call in index.calls():
        if index.callee(modname, call) != "capture":
            continue
        arg = _kwarg(call, "event")
        if arg is not None:
            events |= resolver.resolve(modname, arg)
    return sorted(events)
