"""Services package for business logic.

The re-exports below are resolved LAZILY (PEP 562). As eager
``from app.services.X import Y`` lines they would make every single
``from app.services import <submodule>`` in the codebase drag in
``agent_runner`` -> ``app.agents`` -> the ADK graph -> ``litellm``: thousands of
modules and seconds of import for a pure helper, paid by every xdist worker at
once, and a circular import other modules would have to dodge.

Nothing in ``app/``, ``tests/`` or ``scripts/`` actually imports these twenty names
from here (verified by AST walk) — every caller imports the submodule instead. They
are kept anyway, lazily, so the public surface is unchanged for anything outside
that walk.
"""

from typing import TYPE_CHECKING

# name -> module that defines it
_LAZY: dict[str, str] = {
    "authenticate_google": "app.services.auth",
    "authenticate_user": "app.services.auth",
    "get_user_by_email": "app.services.auth",
    "get_user_by_id": "app.services.auth",
    "register_user": "app.services.auth",
    "request_password_reset": "app.services.auth",
    "resend_verification_email": "app.services.auth",
    "reset_password": "app.services.auth",
    "verify_email": "app.services.auth",
    "send_password_reset_email": "app.services.email",
    "send_verification_email": "app.services.email",
    "create_session": "app.services.adk_session",
    "delete_session": "app.services.adk_session",
    "get_session": "app.services.adk_session",
    "get_session_service": "app.services.adk_session",
    "list_sessions": "app.services.adk_session",
    "list_sessions_paginated": "app.services.adk_session",
    "update_session_state": "app.services.adk_session",
    "get_runner": "app.services.agent_runner",
    "run_agent": "app.services.agent_runner",
}


def __getattr__(name: str):
    """Import the defining submodule on first attribute access, then cache it."""
    module_name = _LAZY.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module

    value = getattr(import_module(module_name), name)
    globals()[name] = value  # subsequent lookups skip __getattr__ entirely
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *_LAZY})


if TYPE_CHECKING:  # keep type checkers and IDEs seeing the real symbols
    from app.services.adk_session import (
        create_session,
        delete_session,
        get_session,
        get_session_service,
        list_sessions,
        list_sessions_paginated,
        update_session_state,
    )
    from app.services.agent_runner import get_runner, run_agent
    from app.services.auth import (
        authenticate_google,
        authenticate_user,
        get_user_by_email,
        get_user_by_id,
        register_user,
        request_password_reset,
        resend_verification_email,
        reset_password,
        verify_email,
    )
    from app.services.email import send_password_reset_email, send_verification_email

__all__ = [
    "send_verification_email",
    "send_password_reset_email",
    "register_user",
    "authenticate_user",
    "authenticate_google",
    "verify_email",
    "request_password_reset",
    "reset_password",
    "get_user_by_email",
    "get_user_by_id",
    "resend_verification_email",
    "get_session_service",
    "create_session",
    "delete_session",
    "get_session",
    "list_sessions",
    "list_sessions_paginated",
    "update_session_state",
    "get_runner",
    "run_agent",
]
