"""The ``limit_error_codes`` extractor from the "Contract extractors" section of
``scripts/dump_contracts.py``.
"""

from __future__ import annotations

from ._index import AppIndex
from ._resolver import LiteralResolver
from ._support import _kwarg


def limit_error_codes(index: AppIndex, resolver: LiteralResolver) -> list[str]:
    """Every ``detail.code`` a plan-limit / feature-gate failure can carry.

    ``LimitExceeded`` takes its code from the call site; ``FeatureLocked`` hard-codes
    one in ``__init__``, so that one is read off a real instance.
    """
    from app.services.plan_limits import FeatureLocked

    codes: set[str] = set()
    for modname, call in index.calls():
        if index.callee(modname, call) != "LimitExceeded":
            continue
        arg = _kwarg(call, "code") or (call.args[0] if call.args else None)
        if arg is not None:
            codes |= resolver.resolve(modname, arg)
    codes.add(FeatureLocked(metric="_", plan="_").code)
    return sorted(codes)
