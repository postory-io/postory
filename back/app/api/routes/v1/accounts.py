"""``/api/v1/accounts`` — connected accounts, the default account, their posting
slots and publish settings (slot times, on/off, finisher: MCP's
``get_publish_settings`` / ``update_publish_settings``);
``/networks/{network}/connect-link``, the link that connects a new one or
reconnects a revoked one; ``/accounts/{connection_id}/choices/{field}`` makes a
new choice of one of the account's own settings (MCP's ``create_account_choice``).

``/slots`` is MCP's ``get_posting_slots``, ``queue=true`` by
default here: the account's next free slots from the queue itself
(``slots_ops.queue_slots``) — the times ``POST /posts`` with ``mode: queue``
and ``scheduled_at: "next_slot"`` take, in that order. (B5 qa: answering the
soonest pace-clean minutes here disagreed with where a queued post landed.)
"""

from __future__ import annotations

from typing import Annotated, Any, Optional

from fastapi import Path, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import Answer, op, public_router
from app.api.v1_invoke import api_operation, invoke
from app.mcp.auth import resolve_caller
from app.mcp.common import parse_uuid
from app.mcp.registry import SCOPE_PUBLISH, ToolClass
from app.mcp.tools_accounts import ConnectNetwork
from app.mcp.tools_publish_settings import Slot
from app.schemas.connection_publish_prefs import MAX_FINISHER_MIN_PARTS
from app.schemas.post import MAX_FIRST_COMMENT_CHARS
from app.services.networks.settings_models import ACCOUNT_CHOICE_LABEL_MAX
from app.services.publish.queue import MAX_SLOTS

router = public_router("Accounts")


class AccountsAnswer(Answer):
    accounts: list[dict[str, Any]]
    default_account: Optional[dict[str, Any]] = None
    #: The user's IANA timezone (``GET /me`` has it too).
    timezone: Optional[str] = None
    #: Settings → Channels in Postory, where the user connects and disconnects accounts.
    manage_url: Optional[str] = None


class DefaultAccountAnswer(Answer):
    default_account: Optional[dict[str, Any]] = None


class SlotsAnswer(Answer):
    slots: list[dict[str, Any]]
    tz: Optional[str] = None
    source: Optional[str] = None
    weekly: Optional[list[dict[str, Any]]] = None
    #: `false` when the user turned the account's posting slots off: no slots,
    #: and `mode: queue` / `"next_slot"` is refused with `slots_off`.
    slots_enabled: Optional[bool] = None
    note: Optional[str] = None


#: How many next slots a call may ask for (``get_posting_slots``' own bounds).
SLOTS_MAX = 10


@router.get("/accounts", response_model=AccountsAnswer, openapi_extra=op("list_accounts"))
async def get_accounts(caller: ApiCaller) -> Response:
    """Every connected account, its limits and the default.
    `limits.text_max` is what the network accepts in one part from that account
    (a draft part's `limit`); an X account whose tier is not read yet also has
    `text_advice` (280): past it, X refuses the post unless the account has Premium.
    `limits.post_types`, where the network has several kinds of post: what a draft's `post_type` may choose.
    `manage_url`: Settings → Channels in Postory; `DELETE /accounts/{connection_id}` disconnects one."""
    return await invoke("list_accounts", caller)


@router.put(
    "/accounts/{connection_id}/default", response_model=DefaultAccountAnswer,
    openapi_extra=op("set_default_account", errors=(404,)),
)
async def put_default_account(caller: ApiCaller, connection_id: Annotated[str, Path(max_length=36)]) -> Response:
    """Make this account the default: the one every write
    and read uses when a request names no `connection_id` (in every AI app
    too). A request that names an account still wins."""
    return await invoke("set_default_account", caller, connection_id=connection_id)


@router.delete(
    "/accounts/default", response_model=DefaultAccountAnswer, openapi_extra=op("set_default_account"),
)
async def delete_default_account(caller: ApiCaller) -> Response:
    """Clear the default account: with 2+ accounts, a request that names none
    is refused `account_choice_required` until one is named or set."""
    return await invoke("set_default_account", caller, clear=True)


@router.get(
    "/accounts/{connection_id}/slots", response_model=SlotsAnswer,
    openapi_extra=op("get_posting_slots", errors=(404,)),
)
async def get_account_slots(
    caller: ApiCaller,
    connection_id: Annotated[str, Path(max_length=36)],
    count: Annotated[Optional[int], Query(
        ge=1, le=SLOTS_MAX, description=f"How many slots, 1-{SLOTS_MAX} (default 5).",
    )] = None,
    after: Annotated[Optional[str], Query(
        max_length=40,
        description="Slots from this time: ISO 8601 (in your Postory time zone when it has no offset), within 30 days (default now).",
    )] = None,
    queue: Annotated[Optional[bool], Query(
        description="Default `true`: the queue's next free slots, as `mode: queue` takes them. `false`: the "
        "soonest times the posting pace allows.",
    )] = None,
    prefer_best_hours: Annotated[Optional[bool], Query(
        description="With `queue=false`: `true` picks times in the hours the account's posts did best (90 days).",
    )] = None,
) -> Response:
    """The account's next free posting slots. By default (`queue=true`) in the
    order `POST /posts` with `mode: queue` takes them (`weekly`: its slot times
    — saved, or two of its best hours, else 09:00 and 17:00 — in `tz`); each is
    at least 2 minutes away, pace-clean, and within 30 days. Slots turned off
    for the account: no slots and `slots_enabled: false`. `queue=false`: the
    soonest times the posting pace allows (10+ minutes apart, 30 per 24 hours),
    or with `prefer_best_hours=true` the free times in the hours the account's
    posts did best."""
    return await invoke(
        "get_posting_slots", caller, connection_id=connection_id, count=count, after=after,
        queue=True if queue is None else queue, prefer_best_hours=prefer_best_hours,
    )


class PublishSettingsAnswer(Answer):
    connection_id: str
    platform: Optional[str] = None
    label: Optional[str] = None
    #: ``enabled`` (false: no queue, `"next_slot"` refused `slots_off`), ``source``
    #: (``user`` saved, ``best_hours`` / ``default`` its defaults), ``tz``, ``weekly``
    #: (``[{weekday 0 Monday..6, time "HH:MM"}]``).
    slots: dict[str, Any]
    #: ``supported`` (the network sends one), ``enabled``, ``text``,
    #: ``delay_seconds`` (null: straight after the thread), ``min_parts``.
    finisher: dict[str, Any]
    #: The account's page in Postory.
    settings_url: Optional[str] = None
    #: ``PATCH``: the fields this call changed (none: everything was already so).
    changed: Optional[list[str]] = None


class UpdatePublishSettingsBody(BaseModel):
    """Only what is sent changes."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    slots: Optional[list[Slot]] = Field(
        None, max_length=MAX_SLOTS,
        description="The account's whole weekly slot list, in the user's timezone; `[]` returns it to its defaults.",
    )
    slots_enabled: Optional[bool] = Field(
        None, description="`false` turns the account's queue off (`\"next_slot\"` is refused `slots_off`); the "
        "saved slots stay.",
    )
    finisher_text: Optional[str] = Field(
        None, max_length=MAX_FIRST_COMMENT_CHARS,
        description="The closing part sent after every thread of `finisher_min_parts`+ parts, within the "
        "network's post limit; `\"\"` clears it. Read when a post sends, so it reaches posts already queued.",
    )
    finisher_enabled: Optional[bool] = Field(None, description="Whether the finisher is sent; on needs text.")
    finisher_delay_seconds: Optional[int] = Field(
        None, description="Wait after the last thread part, 60-7200 seconds; `0` sends it straight after.",
    )
    finisher_min_parts: Optional[int] = Field(
        None, ge=1, le=MAX_FINISHER_MIN_PARTS, description="The fewest thread parts that get the finisher.",
    )


@router.get(
    "/accounts/{connection_id}/publish-settings", response_model=PublishSettingsAnswer,
    openapi_extra=op("get_publish_settings", errors=(404,)),
)
async def get_publish_settings(caller: ApiCaller, connection_id: Annotated[str, Path(max_length=36)]) -> Response:
    """The account's saved posting slots (on or off, saved or its defaults, the
    weekly times) and its finisher. Free. The next free times are `GET …/slots`."""
    return await invoke("get_publish_settings", caller, connection_id=connection_id)


@router.patch(
    "/accounts/{connection_id}/publish-settings", response_model=PublishSettingsAnswer,
    openapi_extra=op("update_publish_settings", errors=(404, 422)),
)
async def patch_publish_settings(
    caller: ApiCaller, connection_id: Annotated[str, Path(max_length=36)], body: UpdatePublishSettingsBody,
) -> Response:
    """Change the account's posting slots or finisher, as its page and the
    composer do; only what is sent changes. Every value is checked first: a
    refused request changes nothing (a network with no finisher:
    `422 capability_unsupported`). Answers the settings, with `changed`."""
    return await invoke(
        "update_publish_settings", caller, connection_id=connection_id, **body.model_dump(exclude_none=True),
    )


class AccountChoiceAnswer(Answer):
    #: ``{connection_id, platform, handle, label}``.
    account: dict[str, Any]
    field: str
    #: ``{value, label, detail}``: `value` is what `network_settings` takes for `field`.
    choice: dict[str, Any]
    #: `true`: a choice of that name was already there (any letter case); nothing was made.
    already_exists: bool
    hint: Optional[str] = None


class CreateAccountChoiceBody(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    name: str = Field(
        min_length=1, max_length=ACCOUNT_CHOICE_LABEL_MAX,
        description=f"The new choice's name, 1-{ACCOUNT_CHOICE_LABEL_MAX} characters (spaces around it trimmed).",
    )

    @field_validator("name", mode="before")
    @classmethod
    def _strip(cls, value):
        # The spaces around it are trimmed before its length is checked (as the web's board form).
        return value.strip() if isinstance(value, str) else value


@router.post(
    "/accounts/{connection_id}/choices/{field}", response_model=AccountChoiceAnswer,
    openapi_extra=op("create_account_choice", errors=(404, 409, 422)),
)
async def post_account_choice(
    caller: ApiCaller,
    connection_id: Annotated[str, Path(max_length=36)],
    field: Annotated[str, Path(max_length=40, description=(
        "A field of `GET /platforms/{platform}/rules?connection_id=…` `account_choices` with `can_create` true."
    ))],
    body: CreateAccountChoiceBody,
) -> Response:
    """Make a new choice of one of the account's own settings on its network
    (a field marked `x-postory-options`; its choices are `account_choices` of
    `GET /platforms/{platform}/rules` with `connection_id`). It is made on the
    user's network account and visible there (public). A choice of that name
    already there (any letter case) is answered with `already_exists: true`:
    a retry makes no second one. A field that takes no new choice:
    `422 capability_unsupported`; a sign-in the network no longer accepts:
    `409 reconnect_required` (`reconnect_url`). Set `choice.value` with
    `network_settings` on `PATCH /drafts/{post_id}`."""
    return await invoke("create_account_choice", caller, connection_id=connection_id, field=field, name=body.name)


class ConnectLinkAnswer(Answer):
    network: Optional[str] = None
    label: Optional[str] = None
    connect_url: Optional[str] = None
    #: The account the link reconnects: ``{connection_id, label,
    #: needs_reconnect}``; absent for a new account's link.
    reconnect: Optional[dict[str, Any]] = None
    #: A new account's link while every channel the account holds is in use: ``{code, current, limit}``;
    #: absent with room.
    limit: Optional[dict[str, Any]] = None
    #: What to tell the user before they open the link.
    note: Optional[str] = None


@router.get(
    "/networks/{network}/connect-link", response_model=ConnectLinkAnswer,
    openapi_extra=op("get_connect_link", errors=(404,)),
)
async def get_connect_link(
    caller: ApiCaller,
    network: Annotated[ConnectNetwork, Path()],
    connection_id: Annotated[Optional[str], Query(
        max_length=36,
        description="An account on `network` to reconnect (a `connection_id` from `GET /accounts`). Omitted: "
        "the link reconnects your `network` account that needs it, if one does; else it connects a new one.",
    )] = None,
) -> Response:
    """A link that opens Postory's connect flow on `network` (`connect_url`,
    Settings → Channels): a new account, or a revoked or expired one
    reconnected (`reconnect` names it). The user opens it in a browser signed
    in to Postory and signs in to the network there. `GET /accounts` then
    lists the account.[$ With every channel in use, `limit` and `note` say
    so: the link does not reach the network's sign-in until there is room.$]"""
    return await invoke("get_connect_link", caller, network=network, connection_id=connection_id)


# --------------------------------------------------------------------------- #
# Disconnect: REST only, never MCP or the agent
# --------------------------------------------------------------------------- #
def _disconnect_summary(result) -> dict:
    from app.mcp.account_disconnect_ops import audit_summary

    return audit_summary(result)


@api_operation(
    scope=SCOPE_PUBLISH, tool_class=ToolClass.DELETE, title="Disconnect an account", destructive=True,
    # The web's disconnect: its commit, the posts it reconciles and the revoke's queueing.
    timeout_s=30.0, summarize_result=_disconnect_summary,
)
async def disconnect_account(connection_id: str, force: bool = False) -> dict:
    """The body of ``DELETE /api/v1/accounts/{connection_id}``; never an MCP
    tool (``list_accounts`` gives the user ``manage_url``)."""
    from app.mcp import account_disconnect_ops

    caller = resolve_caller()
    return await account_disconnect_ops.disconnect(caller, parse_uuid(connection_id, "connection_id"), bool(force))


class DisconnectedAnswer(Answer):
    disconnected: bool
    connection_id: str
    platform: str
    handle: Optional[str] = None
    #: The queued deliveries (`pending`, `reminded`) the disconnect cancelled.
    cancelled_deliveries: int


@router.delete(
    "/accounts/{connection_id}", response_model=DisconnectedAnswer,
    openapi_extra=op("disconnect_account", errors=(404, 409)),
)
async def delete_account(
    caller: ApiCaller,
    connection_id: Annotated[str, Path(max_length=36)],
    force: Annotated[Optional[bool], Query(
        description="`true` disconnects an account that still has queued deliveries, cancelling them.",
    )] = None,
) -> Response:
    """Disconnect an account, as Settings → Channels does; permanent. Postory
    revokes its access at the network and deletes the account with its saved
    data (imported posts, replies, received replies, metrics), its posting
    slots and finisher, its per-account text on drafts, and every delivery on
    it: queued ones and its delivery history. An account with queued
    deliveries is refused `409 account_has_queued_posts` (`queued_deliveries`)
    unless `force=true`. Kept: the posts (one left with no delivery goes back
    to drafts) and what is already published on the network; RSS feeds
    and repeating posts keep their other accounts. Any of the user's
    accounts, suspended or needing a reconnect too."""
    return await invoke("disconnect_account", caller, connection_id=connection_id, force=force or None)
