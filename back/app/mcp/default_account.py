"""The user's default account for AI apps.

One per Postory user (``users.mcp_default_connection_id``), not per grant, so
ChatGPT, Claude and every other client share it. Every account-scoped tool
resolves its account in one order (``accounts._one_account``): the
``connection_id`` the call names, else this default, else the user's only
account, else ``account_choice_required`` — the AI asks the user which, and
offers to make the answer the default.

The default counts only where the tool reaches its platform: a Bluesky default
does not answer an X-only tool, which then falls through to the sole X account
or the question. It is set and cleared only by ``set_default_account`` (the
user's own words). Disconnecting the account deletes its row and the FK
(``ON DELETE SET NULL``) clears the default, so a stale one cannot exist.
"""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from app.mcp.errors import McpFailure


def label_for(platform: Optional[str], handle: Optional[str], name: Optional[str] = None) -> Optional[str]:
    """``"@handle · X"`` — THE name of one account to the user.

    The AI asked "which accounts?" with bare network
    names ("X only", "Bluesky only"), which cannot tell two X accounts apart.
    Every account the server hands a model carries this ready string, and the
    model offers exactly these, one option per account. A Bluesky or Threads
    handle is kept whole (``@name.bsky.social``). With no handle its ``name`` (a Discord
    server, a Telegram channel with no public address); None without either.
    """
    from app.mcp import networks

    # A network whose "handle" is the member's name shows it bare (its
    # registry entry's ``handle_prefix``: LinkedIn's OIDC ``name``).
    who = networks.who(platform, handle) or (name or "").strip()
    return f"{who} · {networks.name(platform)}" if who else None


def label(connection) -> str:
    """``label_for`` of a connection; one with no handle is named by its
    display name, else by its platform and the start of its id, so two such
    accounts still read differently."""
    found = label_for(
        connection.platform, connection.platform_username, getattr(connection, "platform_display_name", None))
    if found:
        return found
    from app.mcp.accounts import platform_name

    return f"account {str(connection.id)[:8]} · {platform_name(connection.platform)}"


def account_ref(connection) -> dict:
    """``{connection_id, platform, handle, label}`` — one account in an answer."""
    return {
        "connection_id": str(connection.id),
        "platform": connection.platform,
        "handle": connection.platform_username,
        "label": label(connection),
    }


def stored_id(db, user_id) -> Optional[UUID]:
    """The user's default connection id as stored, or None."""
    from app.models.user import User

    return (
        db.query(User.mcp_default_connection_id).filter(User.id == user_id).scalar()
    )


def among(db, caller, connections):
    """The default, if it is one of ``connections`` (the caller's own accounts
    on the tool's platforms); else None."""
    if not connections:
        return None
    wanted = stored_id(db, caller.user_id)
    if wanted is None:
        return None
    return next((c for c in connections if c.id == wanted), None)


def run_set(caller, connection_id: Optional[UUID], clear: bool) -> dict:
    """Set or clear the default; ``{"default_account": ref or None}``. Worker thread."""
    from app.database import SessionLocal
    from app.mcp.accounts import publish_platforms, _one_of, _require_connections
    from app.mcp.common import invalid_argument
    from app.models.user import User

    if clear and connection_id is not None:
        raise invalid_argument("Pass connection_id or clear=true, not both.")
    if not clear and connection_id is None:
        raise invalid_argument("Pass connection_id to set the default, or clear=true.")
    db = SessionLocal()
    try:
        connection = None
        if connection_id is not None:
            # Owned and on a publishing platform; any other id is `not_found`
            # and another platform's own account `unsupported_platform`.
            connection = _one_of(
                db, caller, _require_connections(db, caller, publish_platforms()),
                connection_id, publish_platforms(),
            )
        updated = (
            db.query(User)
            .filter(User.id == caller.user_id)
            .update(
                {User.mcp_default_connection_id: connection.id if connection else None},
                synchronize_session=False,
            )
        )
        if not updated:
            raise McpFailure("Postory account not found.", code="not_found")
        db.commit()
        return {"default_account": account_ref(connection) if connection else None}
    finally:
        db.close()
