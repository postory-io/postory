"""What a ``scope_required`` refusal says, and how the agent gets out of it.

Split out of ``registry.py`` (MCP Wave A review) when the tick
hint's re-add clause pushed that file past the 500-line cap.
The seam is "the words and the way out of a
missing permission": ``registry.require_scope`` decides THAT a scope is
missing; this module decides what the user is told and what the agent may do
next. Leaf module — ``errors``, ``links`` and ``scopes`` only.
"""

from __future__ import annotations

from typing import Iterable, Optional

from app.mcp.errors import Denied
from app.mcp.links import ai_apps_url, api_keys_url
from app.mcp.scopes import (
    MCP_SCOPES,
    OPTIONAL_SCOPES,
    REQUIRED_SCOPES,
    SCOPE_DRAFTS,
    canonical,
    label,
    required_for,
)


def _missing_scope_message(scope: str) -> str:
    """Name the missing permission the way the user sees it, and say what to do.

    An OPTIONAL row is a checkbox on the AI apps page and every call reads the
    live grant, so ticking it applies to this app's NEXT call — no reconnect
    and no waiting for a token to expire (``auth.verify_postory_token`` takes
    its ceiling from the client's registration, not the token's ``scp``). The
    always-on rows are a checkbox nowhere (``mcp_grants.grantable_scopes``
    drops drafts), so there the only way through is re-adding the app.
    """
    row = label(scope)
    if scope in OPTIONAL_SCOPES:
        return (
            f'This AI app does not have the "{row}" permission. The user turns '
            "it on for this app in Postory under Settings → AI agents, and it applies to "
            "this app's next call — no reconnect."
        )
    return (
        f'This AI app does not have the "{row}" permission, and it cannot be '
        "switched on in Postory: remove Postory in the AI app and add it again."
    )


#: What ends a ``scope_required`` instead of a retry loop. An optional row
#: also gets ``settings_url`` (the AI apps page); an always-on row has no switch.
#: A box that is ALREADY ticked means the client's own registration never asked
#: for the scope — the ceiling ``auth.verify_postory_token`` reads — and no
#: tick lifts that, so the tick hint names re-adding as the way past it.
_TICK_HINT = (
    "Show the user settings_url and ask them to tick this permission for this "
    "app; if it is already ticked, they remove Postory in this AI app and add "
    "it again. Retry once after they say it is done; if it is refused again, "
    "stop and tell them — do not retry in a loop."
)
_READD_HINT = (
    "Tell the user to remove Postory in this AI app and add it again. Do not "
    "retry until they have — it will be refused the same way."
)


#: An API key's permissions are edited on the API keys tab
#: (``api_keys.update_key_scopes``): the same key works once the box is ticked, so
#: nobody makes a new key (a real user made three in ten hours).
_KEY_HINT = (
    "Show the user settings_url and ask them to turn the permission on for this API "
    "key (Edit permissions on the key). Retry once after they say it is done; if it "
    "is refused again, stop and tell them — do not retry in a loop."
)


def _key_denial(scope: str, held: Iterable[str], requested: str) -> Denied:
    # Every row still missing for this call, in the form's order: one visit ticks them all.
    missing = canonical((set(required_for(requested)) | {scope}) - set(held))
    rows = list(dict.fromkeys(label(s) for s in missing if s in MCP_SCOPES))
    named = ", ".join(f'"{row}"' for row in rows or [label(scope)])
    return Denied(
        f'This API key does not have the "{label(scope)}" permission. Turn on {named} for this key in '
        "Postory under Settings → API keys → Edit permissions, then retry.",
        code="scope_required",
        required_scope=scope,
        settings_url=api_keys_url(),
        hint=_KEY_HINT,
    )


def scope_denial(
    scope: str,
    *,
    api_key: bool = False,
    held: Iterable[str] = (),
    requested: Optional[str] = None,
) -> Denied:
    """The ``scope_required`` refusal for one missing ``scope``; ``api_key``
    when the caller is a ``pst_`` key rather than an OAuth-connected app. A
    key's refusal names every row ``requested`` (the call's own scope, when
    ``scope`` is one of its prerequisites) still misses beyond ``held``."""
    if api_key:
        return _key_denial(scope, held, requested or scope)
    optional = scope in OPTIONAL_SCOPES
    return Denied(
        _missing_scope_message(scope),
        code="scope_required",
        required_scope=scope,
        settings_url=ai_apps_url() if optional else None,  # None drops
        hint=_TICK_HINT if optional else _READD_HINT,
    )
