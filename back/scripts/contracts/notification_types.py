"""The ``notification_types`` extractor from the "Contract extractors" section of
``scripts/dump_contracts.py``.
"""

from __future__ import annotations

from ._index import AppIndex
from ._resolver import LiteralResolver
from ._support import _kwarg


def notification_types(index: AppIndex, resolver: LiteralResolver) -> list[str]:
    """Every ``Notification.type`` value written through ``notifications.upsert``.

    ``upsert`` is the single write path, so walking its call sites is exhaustive.
    The billing ones arrive as a forwarded parameter, which is what the resolver's
    one-hop parameter propagation exists for.
    """
    types: set[str] = set()
    for modname, call in index.calls():
        if index.callee(modname, call) != "upsert":
            continue
        arg = _kwarg(call, "type")
        if arg is not None:
            types |= resolver.resolve(modname, arg)
    return sorted(types)
