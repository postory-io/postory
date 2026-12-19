"""The one server-side refusal of an act a network does not take.

``require_capability(account, name)`` raises a 422 ``capability_unsupported``
when ``name`` is not ``available`` for that account (its network's registry
entry, refined per account by ``capability_state``). The body names the case
in fields — ``network``, ``capability``, ``capability_state``,
``connection_id`` — and ``detail`` is the copy table's English sentence
(``capability_copy``), so a client branches on the code and translates from
the fields, never from the words.
"""

from __future__ import annotations

from typing import Any

from app.services.networks.base import CapState
from app.services.networks.capability_copy import capability_reason

#: The 422 code of an act the account's network does not take.
CAPABILITY_UNSUPPORTED = "capability_unsupported"


def capability_refusal(account: Any, name: str, state: CapState | None = None):
    """The ``CodedHTTPException`` refusing ``name`` for ``account`` (its state
    read from the registry unless the caller already holds it)."""
    from app.services.coded_http_error import CodedHTTPException
    from app.services.networks.registry import get_provider

    platform = getattr(account, "platform", None)
    provider = get_provider(platform)
    if state is None:
        state = provider.capability_state(account, name)
    reason = capability_reason(name, state, provider.network_name) or (
        f"{provider.network_name} cannot do this"
    )
    connection_id = getattr(account, "id", None)
    return CodedHTTPException(
        422,
        reason,
        code=CAPABILITY_UNSUPPORTED,
        fields={
            "network": platform,
            "capability": name,
            "capability_state": state,
            "connection_id": str(connection_id) if connection_id is not None else None,
        },
    )


def require_capability(account: Any, name: str) -> None:
    """422 ``capability_unsupported`` unless ``name`` is available for ``account``."""
    from app.services.networks.registry import get_provider

    state = get_provider(getattr(account, "platform", None)).capability_state(account, name)
    if state != "available":
        raise capability_refusal(account, name, state)
