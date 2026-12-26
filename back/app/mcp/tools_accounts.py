"""MCP tools: which accounts this grant reaches, and how much data each holds.

``list_accounts`` lists the X, Threads, Bluesky and LinkedIn accounts (
LinkedIn) with each platform's publishing limits
and, since S2, every archive account's counts; ``get_archive_summary`` reads X,
Threads and Bluesky (its body is ``archive_summary_ops.py``; LinkedIn has no
archive).

``list_accounts`` is on the base scope — every connection needs an account id
to draft or publish — and carries archive counts only with ``postory:data``;
``get_archive_summary`` is account data outright.

The two tools an agent should call FIRST. Without them it has to guess a
``connection_id`` from a UUID it never saw, and it has no way to know whether
"no results" means "nothing matched" or "that stream was never imported".

Neither tool calls ``read.summary``: the drawer's payload is built for a screen
and carries fields an agent has no use for. They compose from the same
underlying builders instead — the two coverage aggregates, the refresh stamp,
``read.serialize_run`` — so nothing here can drift from what the data page says.

``get_archive_summary`` carries ``credits_available`` and ``can_import``, and
that is the ONLY money in it. The price list went with the preflight pitch it
fed (less credit talk in every answer); "how much do I
have left" is a fair question and this is the one read built to answer it, so
the balance stays, with the one flat ``refresh_price``. Still read-only — it starts
nothing and spends nothing.
"""

from __future__ import annotations

import logging
from typing import Annotated, Optional

import anyio.to_thread
from pydantic import Field, WithJsonSchema

from app.edition_text import sold
from app.mcp import default_account
from app.mcp.archive_summary_ops import _load_archive_summary
from app.mcp.auth import resolve_caller
from app.mcp.accounts import CHOICE_ASK, CHOICE_OFFER
from app.mcp.common import ARCHIVE_PLATFORMS, parse_uuid, publish_connections
from app.mcp.errors import Denied
from app.mcp.gates import require_writer
from app.mcp.links import channels_url
from app.mcp.reconnect import reconnect_action
from app.mcp.registry import SCOPE_DATA, SCOPE_DRAFTS, SCOPE_READ, ToolClass, mcp_tool
from app.mcp.user_time import zone_of
from app.services import cloud_accounts
from app.services.connectors.instagram_graph import instagram_auth_variant
from app.services.dead_connection_deliveries import DEAD_TOKEN_STATUSES
from app.services.networks.registry import publish_platforms
from app.services.videos import model_facts

logger = logging.getLogger(__name__)
from app.services.x_connector_auth import x_requires_reauth

ConnectionId = Annotated[Optional[str], Field(max_length=36)]
#: A network a new account may be connected on: the registry's, not a fixed
#: list (a paused network is not offered). The schema as registered
#: (and REST v1's OpenAPI) lists the public networks alone; an admin's or app
#: reviewer's MCP client is served the networks in preview too (``served_tools``),
#: and a call naming one is accepted for them only (``_connect_link``).
ConnectNetwork = Annotated[
    str, Field(max_length=40), WithJsonSchema({"enum": publish_platforms(), "type": "string"}),
]
CONNECT_TOOL = "get_connect_link"


def served_tools(tools: list) -> list:
    """The catalog this request's client is served (``card_host.on_list_tools``):
    ``get_connect_link``'s ``network`` enum names every network open to the
    token's user, so a strict client of an admin or app reviewer may pass a
    network in preview, and one of a linked copy a network connected on Postory Cloud; anyone else gets the public enum as registered, and no
    preview network's name."""
    from types import SimpleNamespace

    from app.services.cloud_accounts import offered
    from app.services.networks.registry import preview_access

    try:
        from fastmcp.server.dependencies import get_access_token

        claims = (get_access_token().claims or {})
    except Exception:  # noqa: BLE001 — no token: the catalog as registered
        return tools
    user = SimpleNamespace(is_admin=bool(claims.get("is_admin")),
                           is_app_reviewer=bool(claims.get("is_app_reviewer")), user_id=claims.get("user_id"))
    if not (preview_access(user) or offered(user)):
        return tools
    out = []
    for tool in tools:
        network = ((tool.parameters or {}).get("properties") or {}).get("network")
        if tool.name == CONNECT_TOOL and isinstance(network, dict):
            params = {**tool.parameters, "properties": {
                **tool.parameters["properties"], "network": {**network, "enum": publish_platforms(user)},
            }}
            tool = tool.model_copy(update={"parameters": params})
        out.append(tool)
    return out

#: ``list_accounts``' note with 2+ accounts and no default.
#: With a default there is nothing to ask. The
#: same words as the refusal's hint — one option per account by its ``label``,
#: never a bare network list (it named "X only" with two X accounts).
WRITE_CHOICE = (
    "User named no account and has no default. "
    + CHOICE_ASK
    + CHOICE_OFFER
    + ". Act for all only if they say so."
)



def _reconnect_reason(connection) -> Optional[str]:
    """Why the account must be reconnected, or None. ``reauth`` wins — a legacy
    X connection has to go through the new sign-in whatever its token says.
    Same order as the dashboard's ``home_sections._reconnect_reason``."""
    if x_requires_reauth(connection):
        return "reauth"
    status = connection.token_status or "valid"
    return status if status in DEAD_TOKEN_STATUSES else None


def _limits(connection) -> dict:
    """What one post on this account may hold — its network provider's numbers
    (``services/networks``), which ``preflight_publish`` enforces; read through
    the registry alone, so a new network needs no line here."""
    from app.mcp import networks
    from app.services.post_delivery_validation import MAX_PARTS

    provider = networks.provider(connection.platform)
    if provider is None:
        return {}
    text_max = provider.text.publish_limit(connection)
    advice = provider.text.advise_limit(connection)
    threads = provider.thread_mode != "none"
    out: dict = {
        "text_max": text_max,
        # A paid tier unread (X): the network accepts the long limit, but a
        # free account's post past the base one fails there — write for this.
        **({"text_advice": advice} if advice < text_max else {}),
        "text_unit": networks.counting_unit(connection.platform),
        "max_parts": MAX_PARTS if threads else 1,
    }
    if provider.text.max_links is not None:
        out["links_max"] = provider.text.max_links
    if threads:
        # A thread's later parts can need the account's own permission
        # (Threads: replies, `reply_permission_required`).
        out["multi_part"] = provider.capability_state(connection, "thread") == "available"
    out["media"] = networks.media_summary(connection.platform, provider.media_item_limit(connection))
    kinds = networks.post_types(connection.platform)
    if kinds:  # the draft tools' `post_type` choices
        out["post_types"] = list(kinds)
    return out


def _load_accounts(caller) -> dict:
    from app.database import SessionLocal
    from app.models.user import User
    from app.services.x_data import content as content_read

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.id == caller.user_id).first()
        # The clock a time the user says is on (`user_time`).
        tz = zone_of(user)[0]
        connections = publish_connections(db, caller)
        # Settings → Channels, where the user disconnects an account: no MCP tool
        # does (its data goes with it).
        manage = channels_url()
        if not connections:
            return {"accounts": [], "default_account": None, "timezone": tz, "manage_url": manage}
        chosen = default_account.among(db, caller, connections)
        archive_ids = [c.id for c in connections if c.platform in ARCHIVE_PLATFORMS]

        # One account-wide answer to "may an agent publish at all": the ops
        # kill switch, account status, email verification, the user's own pause
        # and plan write access. Reusing the write gate is the only way this
        # cannot drift from what a publish tool will actually do.
        blocked: Optional[str] = None
        try:
            require_writer(db, caller)
        except Denied as exc:
            blocked = exc.code

        # The archive counts are account data: without that permission they
        # are left out rather than zeroed, so "0 posts" never reads as "nothing
        # imported" to an app that simply may not look.
        with_data = SCOPE_DATA in caller.scopes
        # Posts and replies on every archive platform.
        content_totals = (
            content_read.content_totals_for_connections(db, archive_ids)
            if with_data and archive_ids
            else {}
        )

        accounts = []
        for conn in connections:
            reason = blocked or _reconnect_reason(conn)
            counts = content_totals.get(conn.id, {})
            account = {
                "id": str(conn.id),
                # The SAME value as `id`, under the name every tool's parameter
                # uses. This listing is where an agent gets the id it then passes
                # as `connection_id`, and it published only `id` — a rename the
                # model has to perform, and one it gets wrong by passing the X
                # handle or a post id instead. Both keys, so neither spelling is
                # a guess.
                "connection_id": str(conn.id),
                "platform": conn.platform,
                "handle": conn.platform_username,
                # How to name this account to the user ("@h · X").
                "label": default_account.label(conn),
                "display_name": conn.platform_display_name,
                "is_default": chosen is not None and conn.id == chosen.id,
                "can_publish": reason is None,
                # A channel paused past the plan's channels is never listed (
                # `owned_connections` leaves it out); the key stays
                # for the clients that read it.
                "suspended": False,
                "needs_reconnect": _reconnect_reason(conn) is not None,
                "limits": _limits(conn),
            }
            if with_data and conn.platform in ARCHIVE_PLATFORMS:
                account["archive"] = {
                    "posts": int(counts.get("posts", 0)),
                    "replies": int(counts.get("replies", 0)),
                }
            if reason is not None:
                account["reason"] = reason
            if account["needs_reconnect"]:
                account.update(reconnect_action(
                    conn.platform, auth_variant=instagram_auth_variant(conn), account=str(conn.id),
                    on_cloud=cloud_accounts.on_cloud(conn),
                ))
            accounts.append(account)
        out: dict = {
            "accounts": accounts,
            "default_account": default_account.account_ref(chosen) if chosen else None,
            "timezone": tz,
            "manage_url": manage,
        }
        if len(accounts) > 1 and chosen is None:
            # The rule beside the ids the model reads right before
            # it writes — with several accounts it drafted on every one.
            out["write_choice"] = WRITE_CHOICE
            out["hint_id"] = "write_choice"
        return out
    finally:
        db.close()


@mcp_tool(scope=SCOPE_READ, tool_class=ToolClass.READ, title="List connected accounts")
async def list_accounts() -> dict:
    """List the {publish_networks} accounts this connection can
    reach, with their id, and the user's `timezone` (IANA): the clock a time
    they say is on.

    For an all-account read, call the read tool once per `connection_id`.
    `default_account` (`is_default`) is used when the user names no account; with
    2+ accounts and none, `write_choice` says what to ask. Empty when the Postory
    account has none connected (`get_connect_link` connects one).

    Per account: `connection_id` (also `id`), `platform`,
    `handle`, `label` (name it so to the user), `display_name`,
    `suspended` ([$always false: a channel paused past the plan's channels is not listed|always false$]), `needs_reconnect`, `can_publish` with a `reason`
    code when false, and `limits`: what one post may hold there (`text_max` in
    `text_unit`; with a paid tier unread also `text_advice`: write for it
    unless the user has Premium; `links_max`, `max_parts`, `media`;
    `post_types`: the kinds `post_type` may choose there;
    `multi_part` false = only single posts until the user reconnects). A
    `needs_reconnect` account carries a `hint` and the page that fixes it
    (`reconnect_url`): show both to the user.
    No tool disconnects an account: the user does, at `manage_url`.

    No archive, stats or replies on {unread_networks}; with account-data
    access the others carry `archive` counts. Never reaches another Postory account's
    data.
    """
    caller = resolve_caller()
    return await anyio.to_thread.run_sync(_load_accounts, caller)


@mcp_tool(
    scope=SCOPE_DRAFTS, tool_class=ToolClass.WRITE, idempotent=True,
    title="Set the default account",
    destructive=True,  # Overwrites or clears an existing account preference.
)
async def set_default_account(connection_id: ConnectionId = None, clear: bool = False) -> dict:
    """Set or clear the user's default account: the {publish_networks}
    account every Postory tool uses when the user names none, in every AI app.

    Only on the user's words: "make this account my default" or "change my default
    to X" (`connection_id` from `list_accounts`), "no default" (`clear=true`).
    An account the user names still wins. With no default and 2+ accounts,
    tools answer `account_choice_required` until the user picks.

    Returns `default_account` ({connection_id, platform, handle, label}) or
    null.
    Changes nothing else.
    """
    caller = resolve_caller()
    conn_uuid = parse_uuid(connection_id, "connection_id")
    return await anyio.to_thread.run_sync(
        default_account.run_set, caller, conn_uuid, bool(clear)
    )


@mcp_tool(scope=SCOPE_DATA, tool_class=ToolClass.READ, title="Get the data summary")
async def get_archive_summary(connection_id: ConnectionId = None) -> dict:
    """How much {archive_networks} data Postory holds per account, how fresh
    it is and what ran last.

    Without `connection_id`: the default account alone; with no default, every
    account. `list_accounts` gives the id of a named one.

    `posts`/`replies`: `{total, oldest_at, newest_at, without_metrics}`
    (`without_metrics`: views/likes never read). `received_replies`: others'
    replies to the user's posts.

    `refreshed_at` is the account's last refresh; until `cached_until` (an
    hour) its data is [$free to read|read as it is$]. `freshness.stale` = that refresh is over
    an hour old or never ran; NOT that the newest post is old.[$ A refresh
    (`start_import`, or a read of stale data) costs `refresh_price` credits.$]

    `active_run` is a refresh running now: start no other. `voice_ready` is
    absent until the account has enough posts for its post profile.[$
    `credits_available` `null` = unlimited; report it only if asked.$]

    Use it to tell "nothing matched" from "never refreshed" and to bound a
    `since`/`until` window. ISO 8601 UTC. Reads the stored archive only.
    No views on {viewless_networks} (`views_available: false`); no counts
    before `metrics_since`.
    """
    caller = resolve_caller()
    conn_uuid = parse_uuid(connection_id, "connection_id")
    return await anyio.to_thread.run_sync(_load_archive_summary, caller, conn_uuid)


@mcp_tool(scope=SCOPE_READ, tool_class=ToolClass.READ, title="Show this connection's permissions")
# The plan, channels and storage parts, and ``set_renewal``, are the selling edition's alone (``tools_renewals``).
@model_facts.doc(sold=sold(", `plan`: plan or trial, `access`, `trial_available`, spendable `credits_available`, X posts "
                           "left; `channels`: connected, limit, paused; `storage`: library space (`set_renewal` cancels or "
                           "resumes the plan or space)"))
async def get_me() -> dict:
    """Who this connection is: the user id, the user's `timezone` (IANA; times they say are on it), the permissions (scopes) it holds (a call outside them is refused `scope_required`), for an API key its name and kind (`key`; null for an AI app), `notifications`: email and Telegram alert switches (`update_notification_settings`)[[sold]]. Free."""
    from app.mcp import notification_ops, tools_renewals
    from app.mcp.scopes import MCP_SCOPES

    caller = resolve_caller()
    return {
        "user_id": str(caller.user_id),
        "scopes": [scope for scope in MCP_SCOPES if scope in caller.scopes],
        "timezone": await anyio.to_thread.run_sync(_timezone, caller),
        "key": {"name": caller.key_name, "kind": caller.key_kind} if caller.key_kind else None,
        # The four switches of Settings → Notifications; None
        # when unreadable, never a failed get_me.
        "notifications": await anyio.to_thread.run_sync(notification_ops.read_for_me, caller),
        **await tools_renewals.me_parts(caller),
    }


def _timezone(caller) -> str:
    """The user's IANA timezone (``user_time``), UTC when none is saved."""
    from app.database import SessionLocal
    from app.models.user import User

    db = SessionLocal()
    try:
        return zone_of(db.get(User, caller.user_id))[0]
    finally:
        db.close()


@mcp_tool(scope=SCOPE_READ, tool_class=ToolClass.READ, title="Get a link to connect an account")
async def get_connect_link(network: ConnectNetwork, connection_id: ConnectionId = None) -> dict:
    """A link to connect a new `network` account or reconnect a revoked or
    expired one (`connection_id`, else the one that `needs_reconnect`;
    `reconnect` names it). Give the user `connect_url`, then `list_accounts`.
    Never writes.
    """
    caller = resolve_caller()
    wanted = parse_uuid(connection_id, "connection_id")
    return await anyio.to_thread.run_sync(_connect_link, caller, network, wanted)


def _require_connectable(user, network: str) -> None:
    """Refuse a network no new account may be connected on: off the registry
    or paused (``invalid_argument``, as the schema's enum did), or in preview
    and this user neither an admin nor an app reviewer (``network_not_available``).
    In a copy with no app for it that Postory Cloud offers it to, the refusal says
    to link the copy there (``cloud_link.offer``), with ``settings_url``."""
    from app.mcp.common import invalid_argument
    from app.mcp.errors import Denied
    from app.services.cloud_link import offer
    from app.services.networks.registry import (
        NETWORK_NOT_AVAILABLE, PROVIDERS, network_available,
    )

    provider = PROVIDERS.get(network)
    if provider is None or provider.paused:
        raise invalid_argument("network is not a network Postory connects.")
    if not network_available(user, network):
        through_cloud = offer.refusal(user, network)
        if through_cloud:
            raise Denied(through_cloud, code=NETWORK_NOT_AVAILABLE, network=network,
                         connect_through="postory_cloud", settings_url=offer.settings_page())
        raise Denied(
            "This network is not available to this Postory account yet.",
            code=NETWORK_NOT_AVAILABLE, network=network,
        )


def _no_room(db, user_id, network: str) -> Optional[dict]:
    """``limit``, ``note`` and ``buy_url`` of a new account's link when every channel the account holds
    is in use, by the gate the connect itself runs (``check_social_account_limit``); None with room."""
    from app.mcp.links import buy_url, purchase_links_allowed
    from app.models.user import User
    from app.services.access import SubscriptionRequired
    from app.services.plan_limits import LimitExceeded, check_social_account_limit

    try:
        check_social_account_limit(db, db.get(User, user_id), platform=network)
    except SubscriptionRequired:
        return None  # view mode is refused before the body runs (``gates.PLAN_READS``)
    except LimitExceeded as exc:
        url = buy_url()
        return {
            "limit": {"code": exc.code, "current": int(exc.current), "limit": int(exc.limit)},
            # The gate's words sell; a client that may show no purchase hears the fact alone.
            "note": exc.upgrade_message if purchase_links_allowed() else "Every channel this account holds is in use.",
            **({"buy_url": url} if url else {}),
        }
    return None


def _connect_link(caller, network: str, wanted) -> dict:
    """The connect or reconnect link. The app has one OAuth start
    per network; a reconnect is that start with the account cap skipped
    (``links.connect_url(reconnect=True)``), and the user signs in as the
    account to fix. Which account: the one named, else a dead one on that
    network (``_reconnect_reason``)."""
    from app.database import SessionLocal
    from app.mcp.errors import McpFailure
    from app.mcp.links import connect_url
    from app.models.user import User
    from app.services.networks.registry import connects_on_cloud, get_provider

    db = SessionLocal()
    try:
        _require_connectable(db.get(User, caller.user_id), network)
        mine = [c for c in publish_connections(db, caller) if c.platform == network]
        if wanted is not None:
            fixing = [c for c in mine if c.id == wanted]
            if not fixing:
                raise McpFailure(
                    f"No {get_provider(network).label} account of this user has that connection_id.",
                    code="not_found",
                )
        else:
            fixing = [c for c in mine if _reconnect_reason(c) is not None]
        # Read in the session: the row's encrypted meta may be deferred.
        variant = instagram_auth_variant(fixing[0]) if fixing else None
        fixing_id = str(fixing[0].id) if fixing else None
        there = cloud_accounts.on_cloud(fixing[0]) if fixing else connects_on_cloud(caller, network)
        full = None if fixing else _no_room(db, caller.user_id, network)
    finally:
        db.close()
    body: dict = {
        "network": network,
        "label": get_provider(network).label,
        # Before the link: the model says the limit first.
        **(full or {}),
        "connect_url": connect_url(network, reconnect=bool(fixing), auth_variant=variant, account=fixing_id,
                                   on_cloud=there),
        "next": "list_accounts",
    }
    if full:
        body["note"] += f" Tell the user before the link: until there is room, it does not reach the {body['label']} sign-in."
        if mine:
            body["note"] += " To sign in again to a connected one, pass its `connection_id`."
    if fixing:
        account = fixing[0]
        body["reconnect"] = {
            "connection_id": str(account.id),
            "label": default_account.label(account),
            "needs_reconnect": _reconnect_reason(account) is not None,
        }
        body["note"] = (
            "This link reconnects that account: the user signs in to it on the "
            "network, and its drafts, schedules and data stay."
        )
    return body
