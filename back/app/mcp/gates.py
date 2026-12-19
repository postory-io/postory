"""The write gate for MCP tools.

``get_current_active_user`` is what protects every mutating HTTP route. It
cannot run here: an MCP call is a POST into a mounted Starlette app with its own
token (``mcp/auth.py``). So this module re-does the same checks, in the same
order, for the MCP surface — and adds the three that
only exist here: the ops kill switch, the user's own "pause AI access" and the
per-app pause on the grant row.

**View mode** (``services/access``: no trial, no plan, no credits) is closed by default:
:func:`admit` runs before every tool body (``mcp/guard``) and refuses a tool that changes
anything unless :data:`VIEW_MODE_TOOLS` lists it — the same line ``api/view_mode.py`` draws
for the app.

Read tools do NOT go through :func:`require_writer`. A view-mode account may read its own
archive over MCP exactly as it may in the app. (A read's 1-credit refresh of
data over an hour old does — ``auto_refresh`` — and a refusal there only skips
the refresh.) The user's pause is the one
check that stops reads too — the registry wrapper refuses every tool call with
``access_paused_denial`` before the body runs — and it is repeated here for the
in-process callers that reach this gate without a tool call
(``services/mcp_approvals``: approving an AI publish in the browser).
Postory's own chat refreshing the user's data (``caller.in_app``) takes
:func:`require_in_app_writer`: the user state without those switches; its
reply sends take :func:`require_in_app_publisher` (:func:`publisher_for`).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Optional

from app.config import settings
from app.mcp.auth import McpCaller
from app.mcp.errors import Denied
from app.models.user import BLOCKED_STATUSES, User

#: Writing drafts: open in view mode, closed to a new account that never started its first
#: trial or plan (``signup_welcome.awaits_first_plan``).
DRAFT_TOOLS = frozenset({
    "create_draft", "update_draft", "duplicate_draft", "archive_draft", "restore_draft", "bulk_drafts",
})
#: What view mode may still do here: drafts, and removing or stopping what is already there.
#: A tool named nowhere is closed, so a new one stays closed until someone opens it.
VIEW_MODE_TOOLS = DRAFT_TOOLS | frozenset({
    "delete_draft", "bulk_delete_drafts",
    # The account's own: what it hears, what it tells us, what it stops paying for.
    "send_feedback", "update_notification_settings", "set_renewal",
    # Removing and stopping.
    "disconnect_account", "disconnect_tool_connector",
    "cancel_scheduled", "remove_delivery", "delete_published_post", "cancel_import",
    "delete_library_media", "bulk_delete_library_media", "remove_media", "delete_media_folder",
    "delete_feed", "delete_element", "delete_label", "delete_set", "delete_skill",
    "delete_webhook",
    "revoke_preview_link", "revoke_review_link",
})
#: Reads that only start what a plan is needed for: a connection, a feed.
PLAN_READS = frozenset({"get_connect_link", "get_tool_connector_link", "preview_feed"})

#: The running tool is one view mode leaves open, so :func:`require_writer` inside its body
#: does not ask for a plan. A part of it that needs one asks :func:`require_plan` itself.
_OPEN_CALL: ContextVar[bool] = ContextVar("mcp_view_mode_open", default=False)


#: The one wording for "the owner paused AI access", on every surface that
#: refuses for it — the tool wrapper and the write gate. A tool error is our own
#: string, never user input (``mcp/errors``).
ACCESS_PAUSED_MESSAGE = (
    "The owner of this Postory account has paused AI access. Nothing works "
    "until they resume it in Postory → Settings → AI agents."
)


#: The same, for one app the owner paused on its own. Deliberately says "this AI
#: app", not "AI access": the account still works and the user's other apps are
#: untouched, so an agent must not tell them to look at the global switch.
APP_PAUSED_MESSAGE = (
    "The owner paused this AI app in Postory. Nothing works until they resume "
    "it in Postory → Settings → AI agents."
)


def access_paused_denial() -> Denied:
    """The refusal for a paused account. Audited as ``denied``."""
    return Denied(ACCESS_PAUSED_MESSAGE, code="access_paused")


def app_paused_denial() -> Denied:
    """The refusal for one paused app. Audited as ``denied``, like its sibling."""
    return Denied(APP_PAUSED_MESSAGE, code="app_paused")


def require_writer(db, caller: McpCaller, *, read_only_ok: bool = False) -> User:
    """The caller's User row, or a :class:`Denied` saying why it may not write.

    Order matters and mirrors ``get_current_active_user``: the ops switch
    first (an incident must not depend on per-user state), then existence,
    then account status, then email verification, then the user's own pause,
    then plan write access.

    ``read_only_ok``: a write the app lets an account in view mode make
    (notification preferences, disconnecting an account) skips the plan check alone;
    every other check stands.

    Postory's own chat acting as the user (``caller.in_app``: an operation's
    body run by the Home chat) takes :func:`require_in_app_writer`,
    as :func:`publisher_for` does: the AI-app switches govern outside apps.
    """
    if getattr(caller, "in_app", False):
        if read_only_ok:
            return _writer(db, caller, external=False, plan=False)
        return require_in_app_writer(db, caller)
    if not settings.mcp_writes_enabled:
        raise Denied(
            "Postory has AI-app writes switched off right now. Reading still works.",
            code="writes_disabled",
        )
    return _writer(db, caller, external=True, plan=not read_only_ok)


def require_in_app_writer(db, caller) -> User:
    """The user state :func:`require_writer` checks, without the AI-app switches.

    For Postory's own chat acting as the user (``caller.in_app``):
    the account must exist, not be blocked, be verified and have write access —
    but the ops switch for AI-app writes, the user's "pause AI access" and a
    per-app pause govern outside apps, not the user's own chat in Postory, so
    they are not checked (``services/studio_publish`` splits its gates the same
    way). Ownership of the account the call touches stays its caller's check.
    """
    return _writer(db, caller, external=False)


def _writer(db, caller, *, external: bool, plan: bool = True) -> User:
    """The checks after the ops switch, in :func:`require_writer`'s order;
    ``external`` adds the AI-access pauses, ``plan`` the plan's write access."""
    user = db.query(User).filter(User.id == caller.user_id).first()
    if user is None:
        raise Denied("This Postory account no longer exists.", code="account_gone")
    if user.status in BLOCKED_STATUSES:
        raise Denied(
            "This Postory account cannot publish or edit right now.",
            code="account_blocked",
            # No page clears this one — it is a moderation state — so the remedy
            # is the support inbox, from settings rather than typed here.
            hint=(
                "Nothing the agent can do clears this. Tell the user to contact "
                + (f"Postory support at {settings.support_email}." if settings.support_email
                   else "whoever runs this copy of Postory.")
            ),
        )
    if not user.is_admitted:
        raise Denied(
            "Verify your email address in Postory before an AI app can create "
            "or publish posts.",
            code="email_unverified",
        )
    if external and user.mcp_access_paused_at is not None:
        raise access_paused_denial()
    # The per-app pause, in the same place and the same order as the registry's.
    # Read off the caller rather than re-queried: the verifier already loaded the
    # grant row for this request (``mcp/auth._load_caller_snapshot``), so there is
    # no second round trip and no window where the two checks disagree.
    # ``getattr``: an in-process caller built by hand (``services/mcp_approvals``)
    # is a bare namespace, and that path has already asked
    # ``publish.mcp_authorization.grant_allowed``, which reads the column itself.
    if external and getattr(caller, "grant_paused", False):
        raise app_paused_denial()

    if plan and not _OPEN_CALL.get():
        require_plan(user)
    return user


def require_plan(user: User, *, first: bool = False) -> None:
    """Refuse an account in view mode; ``first``: only one that never had a trial or a plan."""
    from app.mcp.errors import entitlement_message
    from app.mcp.links import purchase_links_allowed, trial_open
    from app.plans import TRIAL_DAYS
    from app.services.access import SubscriptionRequired, require_write_access
    from app.services.signup_welcome import require_first_plan

    try:
        require_first_plan(user)
        if not first:
            require_write_access(user)
    except SubscriptionRequired as exc:
        message = entitlement_message(exc.code, exc.message)
        if purchase_links_allowed():
            # The app opens the plans with the trial first; here these words are all the user hears.
            message += (
                f" The user can start a free {TRIAL_DAYS}-day trial at buy_url." if trial_open(user)
                else " The user can choose a plan at buy_url."
            )
        raise Denied(message, code=exc.code) from exc


def admit(caller: McpCaller, tool: str, *, changes: bool) -> None:
    """Refuse ``tool`` to an account in view mode unless it is open there. Runs before the body
    of every tool (``changes``: one that is not a read)."""
    closed = tool in PLAN_READS or (changes and tool not in VIEW_MODE_TOOLS)
    if not closed and tool not in DRAFT_TOOLS:
        return
    from app.database import SessionLocal

    with SessionLocal() as db:
        user = db.get(User, caller.user_id)
        if user is not None and user.status not in BLOCKED_STATUSES and user.is_admitted:
            require_plan(user, first=not closed)  # a blocked or unverified account has its own, truer refusal


@contextmanager
def open_call(tool: str) -> Iterator[None]:
    """One call's span: inside it :func:`require_writer` knows whether view mode leaves
    ``tool`` open. Over with the call, so nothing run after it inherits the answer."""
    token = _OPEN_CALL.set(tool in VIEW_MODE_TOOLS)
    try:
        yield
    finally:
        _OPEN_CALL.reset(token)


def require_publisher(db, caller: McpCaller) -> User:
    """``require_writer`` plus the publish-specific kill switch."""
    if not settings.mcp_publish_enabled:
        raise Denied(
            "Postory has AI-app publishing switched off right now.",
            code="publish_disabled",
        )
    return require_writer(db, caller)


def require_in_app_publisher(db, caller) -> User:
    """:func:`require_publisher` for Postory's own chat (``caller.in_app``).

    The user state of :func:`require_in_app_writer` and nothing more: the
    AI-app publish switch (``mcp_publish_enabled``), like the writes switch,
    the user's "pause AI access" and a paused app, governs outside apps. A
    Studio publish keeps no ops switch either (``services/studio_publish``);
    the click on the chat's own card is the approval. Used by the reply ops
    for a Studio caller (``services/studio_replies``).
    """
    return require_in_app_writer(db, caller)


def publisher_for(db, caller) -> User:
    """The publish gate for this caller: the user's own chat (``in_app``) takes
    :func:`require_in_app_publisher`, every AI app :func:`require_publisher`."""
    if getattr(caller, "in_app", False):
        return require_in_app_publisher(db, caller)
    return require_publisher(db, caller)


def access_paused_at(user: User) -> Optional[datetime]:
    """Normalized to UTC — the column is read by Settings and by the gate."""
    value = user.mcp_access_paused_at
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value
