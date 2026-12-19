"""An account's own choices of a post setting:
the values of a settings field marked ``x-postory-options`` (a Pinterest board)
are the account's, read live from its network — never the catalog's.

* :func:`read` — ``get_platform_rules`` with a ``connection_id`` answers them as
  ``account_choices: {field: {options, can_create}}``. A failed read (a dead
  sign-in, the network's refusal, no answer in time) keeps the rules answer and
  says in that field's entry what failed (``error``: a code, and what the user
  does).
* :func:`create` — ``create_account_choice`` (and ``POST
  /api/v1/accounts/{connection_id}/choices/{field}``) makes one on the account,
  the web composer's own engine (the provider's ``create_account_choice``). A
  choice of that name already there (case-insensitive) is the answer, with
  ``already_exists: true``: a retry makes no second one.

Every network fact is the provider's (``account_choice_fields``,
``creatable_choice``): nothing here names a network. The account
gates are the web route's: the caller's own account, on a network open to them
(``publish_platforms``), not suspended by the plan's account cap.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional
from uuid import UUID

from app.mcp import networks
from app.mcp.errors import McpFailure
from app.services import cloud_accounts

logger = logging.getLogger(__name__)

#: How long a choices read may take inside ``get_platform_rules`` (its own limit is 15 s).
READ_TIMEOUT_S = 10.0
#: What a served schema's ``x-postory-options`` says instead of the web session's path.
OPTIONS_POINTER = "account_choices"


def _run(coro, timeout: Optional[float] = None):
    """A provider coroutine on this worker thread (its own event loop)."""
    return asyncio.run(asyncio.wait_for(coro, timeout) if timeout else coro)


def _status(exc: BaseException) -> Optional[int]:
    from fastapi import HTTPException

    return exc.status_code if isinstance(exc, HTTPException) else None


def _reconnect(account) -> dict:
    from app.mcp.reconnect import reconnect_action

    return {
        "code": "reconnect_required",
        "message": f"{networks.name(account.platform)} no longer accepts this account's sign-in: the user "
                   "reconnects it.",
        **reconnect_action(account.platform, account=str(account.id), on_cloud=cloud_accounts.on_cloud(account)),
    }


def failure(account, exc: BaseException) -> dict:
    """What failed, as an entry's ``error``: a code, its message, what the user does."""
    from app.mcp.errors import error_body

    if _status(exc) == 401:
        return _reconnect(account)
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return {"code": "temporarily_unavailable",
                "message": f"{networks.name(account.platform)} did not answer in time. Try again."}
    if _status(exc) is None and not isinstance(exc, McpFailure):
        logger.warning("[MCP:choices] read for %s failed", account.id, exc_info=True)
        return {"code": "temporarily_unavailable",
                "message": "Postory could not read these choices now. Try again."}
    return error_body(exc)


def _suspended(db, caller, account) -> Optional[dict]:
    """The plan's refusal of a suspended account (``connection_suspended``), or None."""
    from app.mcp.errors import error_body
    from app.models.user import User
    from app.services.plan_limits import LimitExceeded, require_connection_active

    user = db.get(User, caller.user_id)
    if user is None:
        return None
    try:
        require_connection_active(db, user, account.id)
    except LimitExceeded as exc:
        return error_body(exc)
    return None


def schema_for_apps(schema: Optional[dict]) -> Optional[dict]:
    """A provider's settings schema as MCP and /api/v1 serve it: a field the creator
    picks on Postory's review screen (``x-postory-creator-preview``) left out — no
    app sets it — and ``x-postory-options`` pointing at ``account_choices`` (read
    with ``connection_id``), never the web session's path."""
    import copy

    from app.services.networks.settings_models import CREATOR_PREVIEW, OPTIONS

    if not schema:
        return schema
    out = copy.deepcopy(schema)
    props = out.get("properties")
    if not isinstance(props, dict):
        return out
    hidden = [k for k, v in props.items() if isinstance(v, dict) and v.get(CREATOR_PREVIEW)]
    for key in hidden:
        props.pop(key)
    if hidden and isinstance(out.get("required"), list):
        out["required"] = [k for k in out["required"] if k not in hidden]
    for spec in props.values():
        if isinstance(spec, dict) and spec.get(OPTIONS):
            spec[OPTIONS] = OPTIONS_POINTER
    return out


def unlisted(platform: str) -> Optional[dict]:
    """With no ``connection_id``: the note that a network's account choices are listed
    only for one account; None for a network with none."""
    provider = networks.provider(platform)
    fields = provider.account_choice_fields() if provider is not None else ()
    if not fields:
        return None
    return {
        "account_choices": None,
        "account_choices_note": (
            f"{', '.join(fields)} take{'s' if len(fields) == 1 else ''} one of the account's own choices: "
            "none is listed without connection_id. Pass it to read account_choices."
        ),
    }


def read(db, caller, account) -> Optional[dict]:
    """``{field: {options, can_create[, error]}}`` for ``account``; None when its
    network has no such field. ``options`` is null when the read failed."""
    provider = networks.provider(account.platform)
    fields = provider.account_choice_fields() if provider is not None else ()
    if not fields:
        return None
    blocked = _suspended(db, caller, account)
    out: dict[str, dict] = {}
    for field in fields:
        entry: dict[str, Any] = {"options": None, "can_create": provider.creatable_choice(field)}
        if blocked is not None:
            entry["error"] = blocked
        else:
            try:
                entry["options"] = _run(provider.account_choices(db, account, field), READ_TIMEOUT_S)
            except Exception as exc:  # noqa: BLE001 — a failed read is the entry's error, never the rules'
                entry["error"] = failure(account, exc)
        out[field] = entry
    return out


#: A preflight issue of a setting the user must pick that is still empty
#: (``publish_media_pinterest.missing_choice_issues``).
SETTING_REQUIRED = "setting_required"


def issue_hint(issue: Any, body: dict) -> None:
    """On a ``setting_required`` issue (a schedule, publish or preflight refusal's):
    how an app fills it — the account's own choices first where the field takes
    them (``account_choices``), then ``network_settings``."""
    from app.services.networks.settings_models import OPTIONS

    if body.get("code") != SETTING_REQUIRED or body.get("hint"):
        return
    facts = getattr(getattr(issue, "exc", None), "fields", None) or {}
    platform = body.get("platform") or facts.get("platform")
    name = facts.get("field") or str(body.get("field") or "").removeprefix("settings.")
    provider = networks.provider(platform)
    if provider is None or not name:
        return
    spec = (provider.settings_schema().get("properties") or {}).get(name) or {}
    body.setdefault("network", provider.platform)
    body.setdefault("setting", name)
    if spec.get(OPTIONS):
        body["hint"] = (
            f"get_platform_rules with the account's connection_id lists its {name} choices "
            f"(account_choices.{name}; create_account_choice makes one only when the user asks); set one with "
            f"update_draft network_settings {{connection_id: {{\"{name}\": value}}}}."
        )
        body["hint_id"] = "pick_account_choice"
    else:
        body["hint"] = (
            f"Set it with update_draft network_settings {{connection_id: {{\"{name}\": value}}}} "
            "(get_platform_rules settings_schema)."
        )
        body["hint_id"] = "fill_setting"


def _same(options: list[dict], label: str) -> Optional[dict]:
    wanted = label.casefold()
    return next((o for o in options if str(o.get("label") or "").strip().casefold() == wanted), None)


def _unsupported(account, provider, field: str) -> McpFailure:
    from app.services.networks.capability_gate import CAPABILITY_UNSUPPORTED

    creatable = [f for f in provider.account_choice_fields() if provider.creatable_choice(f)]
    name = networks.name(account.platform)
    return McpFailure(
        f"Postory makes no new {field or 'choice'} on {name}: "
        + (f"its only field that takes one is {', '.join(creatable)}." if creatable
           else f"no {name} setting takes a choice made here."),
        code=CAPABILITY_UNSUPPORTED,
        network=account.platform,
        capability="create_account_choice",
        capability_state="unsupported",
        connection_id=str(account.id),
        field=field or None,
        fields=creatable,
    )


def _answer(account, field: str, choice: dict, *, already_exists: bool) -> dict:
    from app.mcp.default_account import account_ref

    return {
        "account": account_ref(account),
        "field": field,
        "choice": choice,
        "already_exists": already_exists,
        "hint": f"Set it on a draft: update_draft network_settings {{\"{account.id}\": "
                f"{{\"{field}\": \"{choice.get('value')}\"}}}}.",
        "hint_id": "set_account_choice",
    }


def create(caller, connection_id: UUID, field: Optional[str], name: Optional[str]) -> dict:
    """Worker thread: make one choice of ``field`` named ``name`` on the account."""
    from app.database import SessionLocal
    from app.mcp.accounts import _one_of, publish_connections, publish_platforms
    from app.mcp.gates import require_writer
    from app.services.networks.settings_models import ACCOUNT_CHOICE_LABEL_MAX
    from app.services.plan_limits import require_connection_active

    db = SessionLocal()
    try:
        user = require_writer(db, caller)
        account = _one_of(db, caller, publish_connections(db, caller), connection_id, publish_platforms())
        provider = networks.provider(account.platform)
        field = (field or "").strip()
        if provider is None or field not in provider.account_choice_fields() or not provider.creatable_choice(field):
            raise _unsupported(account, provider, field)
        label = (name or "").strip()
        if not 1 <= len(label) <= ACCOUNT_CHOICE_LABEL_MAX:
            raise McpFailure(f"name is 1-{ACCOUNT_CHOICE_LABEL_MAX} characters (spaces around it trimmed).",
                             code="invalid_argument", field="name")
        require_connection_active(db, user, account.id)  # the plan's account cap: connection_suspended
        try:
            same = _same(_run(provider.account_choices(db, account, field)), label)
            if same is not None:
                return _answer(account, field, same, already_exists=True)
            made = _run(provider.create_account_choice(db, account, field, label))
        except Exception as exc:
            if _status(exc) == 401:
                body = _reconnect(account)
                raise McpFailure(body.pop("message"), **body) from None
            raise
        return _answer(account, field, made, already_exists=False)
    finally:
        db.close()


__all__ = ["OPTIONS_POINTER", "SETTING_REQUIRED", "create", "failure", "issue_hint", "read", "schema_for_apps", "unlisted"]
