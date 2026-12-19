"""What ``get_publish_settings`` and ``update_publish_settings`` DO — one account's
posting slots and finisher.

The DB half of ``tools_publish_settings.py``; ``GET`` / ``PATCH
/api/v1/accounts/{connection_id}/publish-settings`` run the same operations.
The write is the app's own engine,
``services/publish/account_prefs.apply`` (the account page's slot editor and the
composer's finisher): every value checked before the one commit, through the
app's request models (``PostingSlotsUpdate``, ``PublishPrefsUpdate``). A refusal
is our code for an API or model reader: the network's missing finisher is the
registry's ``capability_unsupported`` (``capability_gate``); a value out of its
rule is ``invalid_argument`` naming its field.

The finisher text is the user's own words, answered as a saved setting to show
or change (``engineering.md`` § Conventions).
"""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from pydantic import ValidationError

from app.mcp import links
from app.mcp.accounts import _one_of, publish_platforms
from app.mcp.common import publish_connections, read_scope_connections
from app.mcp.errors import McpFailure
from app.mcp.gates import require_writer
from app.services.publish.account_prefs import FINISHER_FIELDS


def _body(db, conn, prefs) -> dict:
    from app.mcp.default_account import label_for
    from app.services.publish.account_prefs import finisher_view
    from app.services.publish.queue import account_slots

    found = account_slots(db, conn, prefs=prefs)
    finisher = finisher_view(conn, prefs)
    return {
        "connection_id": str(conn.id),
        "platform": conn.platform,
        "label": label_for(conn.platform, conn.platform_username),
        "slots": {
            "enabled": found.enabled,
            "source": found.source,
            "tz": found.tz,
            "weekly": [slot.as_dict() for slot in found.slots],
        },
        "finisher": {
            "supported": finisher["supported"],
            "enabled": finisher["finisher_enabled"],
            "text": finisher["finisher_text"] or "",
            "delay_seconds": finisher["finisher_delay_seconds"],
            "min_parts": finisher["finisher_min_parts"],
        },
        "settings_url": links.channel_settings_url(conn.id),
    }


def read(caller, connection_id: Optional[UUID]) -> dict:
    from app.database import SessionLocal
    from app.services.post_plan import load_prefs

    db = SessionLocal()
    try:
        scoped, _ids, _handles = read_scope_connections(db, caller, connection_id, publish_platforms())
        conn = scoped[0]
        return _body(db, conn, load_prefs(db, conn.id))
    finally:
        db.close()


def _invalid(exc: ValidationError) -> McpFailure:
    from app.mcp.input_validation import validation_error_body

    body = validation_error_body(exc)
    return McpFailure(body["message"], code=body["code"], issues=body["issues"])


def _change(changes: dict):
    """The sent values as the app's request models take them; nothing written."""
    from app.schemas.connection_publish_prefs import PublishPrefsUpdate
    from app.schemas.connection_slots import PostingSlotsUpdate
    from app.services.publish.account_prefs import PrefsChange

    sent = {k: v for k, v in changes.items() if v is not None}
    if not sent:
        raise McpFailure("Nothing to change: send at least one field.", code="invalid_argument")
    try:
        finisher = {name: sent[name] for name in FINISHER_FIELDS if name in sent}
        if finisher:
            model = PublishPrefsUpdate(**finisher)
            finisher = model.model_dump(include=model.model_fields_set)
        slots = None
        if "slots" in sent:
            slots = [item.model_dump() for item in PostingSlotsUpdate(slots=sent["slots"]).slots]
    except ValidationError as exc:
        raise _invalid(exc) from None
    return PrefsChange(finisher=finisher, slots=slots, slots_enabled=sent.get("slots_enabled"))


def _refusal(conn, exc) -> McpFailure:
    """``account_prefs.PrefsRefused`` (the app's coded 422) in our codes."""
    if exc.code == "finisher_unsupported":
        from app.services.networks.capability_gate import capability_refusal

        coded = capability_refusal(conn, "finisher")
        return McpFailure(str(coded.detail), code=coded.code, **coded.fields)
    if exc.code == "finisher_too_long":
        return McpFailure(
            f"`finisher_text` is {exc.fields['count']:,} characters; this account's network takes "
            f"{exc.fields['limit']:,}.",
            code="invalid_argument", field="finisher_text", **exc.fields,
        )
    if exc.code == "finisher_text_required":
        return McpFailure("A finisher turned on needs `finisher_text`.", code="invalid_argument",
                          field="finisher_text")
    return McpFailure(str(exc.detail), code="invalid_argument", field="slots")


#: The answer's keys each changed field reads: ``slots`` is its times AND whose they
#: are (the defaults saved as the user's own, or handed back, is a change the page shows).
_FIELDS = {
    "slots": ("slots", ("weekly", "source")), "slots_enabled": ("slots", ("enabled",)),
    "finisher_text": ("finisher", ("text",)), "finisher_enabled": ("finisher", ("enabled",)),
    "finisher_delay_seconds": ("finisher", ("delay_seconds",)), "finisher_min_parts": ("finisher", ("min_parts",)),
}


def update(caller, connection_id: UUID, changes: dict) -> dict:
    from app.database import SessionLocal
    from app.services.post_plan import load_prefs
    from app.services.publish import account_prefs

    db = SessionLocal()
    try:
        user = require_writer(db, caller)
        conn = _one_of(db, caller, publish_connections(db, caller), connection_id, publish_platforms())
        change = _change(changes)
        before = _body(db, conn, load_prefs(db, conn.id))
        try:
            prefs = account_prefs.apply(db, user, conn, change)
        except account_prefs.PrefsRefused as exc:
            db.rollback()
            raise _refusal(conn, exc) from None
        after = _body(db, conn, prefs)
        changed = [
            name for name, (group, keys) in _FIELDS.items()
            if any(before[group][key] != after[group][key] for key in keys)
        ]
        return {**after, "changed": changed}
    finally:
        db.close()


__all__ = ["read", "update"]
