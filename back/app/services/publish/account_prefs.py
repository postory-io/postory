"""One account's publish prefs, changed: its finisher and its posting slots.

The one engine behind the app's ``PUT /api/accounts/{id}/publish-prefs``, ``…/slots``
and ``…/slots/enabled`` and MCP's / ``/api/v1``'s ``update_publish_settings``:
every value is checked before anything is
written, then the one ``connection_publish_prefs`` row is written in one commit.
The row is shared (``models/connection_publish_prefs.py``): a change writes only
the columns it names.

* the finisher — a closing part sent after every thread of at least
  ``finisher_min_parts`` parts (``post_plan.effective_delivery_plan``, read when a
  delivery SENDS, so a change reaches deliveries already queued) — only on a
  network whose registry entry takes one (``capabilities.finisher``); an enabled
  finisher needs text, and the text fits the account's own publish limit;
* the slots — the account's weekly posting times (``publish/queue.py``, read when
  a post is QUEUED: "next slot" scheduling and the feeds' auto-publish); ``[]``
  returns the account to its default slots; ``slots_enabled`` false turns its
  queue off and keeps the saved slots.

A refusal is the app route's own 422 ``CodedHTTPException`` (its ``code`` and named
``fields``; the prose stays in the scanned literal, ``test_server_strings.py``): the
app answers it as is, MCP and ``/api/v1`` map its ``code`` to theirs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from app.services.coded_http_error import CodedHTTPException

#: The finisher fields a change may name (``PublishPrefsUpdate``'s).
FINISHER_FIELDS = ("finisher_enabled", "finisher_text", "finisher_delay_seconds", "finisher_min_parts")

#: What :func:`apply` raises before anything is written.
PrefsRefused = CodedHTTPException


@dataclass
class PrefsChange:
    """What one call changes; an absent key / ``None`` changes nothing.

    ``finisher``: a validated ``PublishPrefsUpdate``'s fields that were SENT
    (``finisher_text`` ``None`` or "" clears the text, ``finisher_delay_seconds``
    ``None`` sends it straight after the thread). ``slots``: the whole new list
    (``[]``: back to the defaults). ``slots_enabled``: the queue on or off."""

    finisher: dict = field(default_factory=dict)
    slots: Optional[list] = None
    slots_enabled: Optional[bool] = None


def takes_finisher(platform: Optional[str]) -> bool:
    """Whether the account's network sends a finisher: its registry entry
    (``capabilities.finisher``)."""
    from app.services.networks.registry import supports

    return supports(platform, "finisher")


def _finisher_after(connection, prefs, sent: dict) -> dict:
    """The finisher columns as they will be saved, every rule checked; nothing written."""
    from app.services.posts.comment import over_limit

    if not takes_finisher(connection.platform):
        raise CodedHTTPException(
            422, "This network sends no reply chain, so it has no finisher.",
            code="finisher_unsupported", fields={"platform": connection.platform},
        )
    text = (
        (sent["finisher_text"] or "").strip() or None
        if "finisher_text" in sent
        else (prefs.finisher_text if prefs else None)
    )
    enabled = (
        bool(sent["finisher_enabled"])
        if sent.get("finisher_enabled") is not None
        else bool(prefs.finisher_enabled if prefs else False)
    )
    if enabled and not text:
        raise CodedHTTPException(
            422, "Write the finisher's text before turning it on.", code="finisher_text_required",
        )
    over = over_limit(connection, text or "")
    if over is not None:
        limit, count = over
        raise CodedHTTPException(
            422, "The finisher is longer than this account's network allows.",
            code="finisher_too_long", fields={"platform": connection.platform, "limit": limit, "count": count},
        )
    after = {"finisher_text": text, "finisher_enabled": enabled}
    if "finisher_delay_seconds" in sent:
        after["finisher_delay_seconds"] = sent["finisher_delay_seconds"]
    if sent.get("finisher_min_parts") is not None:
        after["finisher_min_parts"] = sent["finisher_min_parts"]
    return after


def _slots_after(slots: list) -> list[dict]:
    from app.services.publish.queue import SlotsInvalid, parse_slots

    try:
        return [slot.as_dict() for slot in parse_slots(slots)]
    except SlotsInvalid as exc:
        raise CodedHTTPException(422, str(exc), code="slots_invalid") from None


def apply(db, user, connection, change: PrefsChange):
    """Check every value of ``change``, then write them in one commit; the saved row.

    Raises :data:`PrefsRefused` (a coded 422) before anything is written."""
    from app.models.connection_publish_prefs import ConnectionPublishPrefs
    from app.services.post_plan import load_prefs

    prefs = load_prefs(db, connection.id)
    columns: dict = {}
    if change.finisher:
        columns.update(_finisher_after(connection, prefs, change.finisher))
    if change.slots is not None:
        columns["slots"] = _slots_after(change.slots)
    if change.slots_enabled is not None:
        columns["slots_enabled"] = bool(change.slots_enabled)
    if prefs is None:
        prefs = ConnectionPublishPrefs(connection_id=connection.id, user_id=user.id)
        db.add(prefs)
    for name, value in columns.items():
        setattr(prefs, name, value)
    db.commit()
    db.refresh(prefs)
    return prefs


def finisher_view(connection, prefs) -> dict:
    """The account's finisher as the app's ``GET …/publish-prefs`` answers it."""
    supported = takes_finisher(connection.platform)
    if prefs is None:
        return {"supported": supported, "finisher_enabled": False, "finisher_text": None,
                "finisher_delay_seconds": None, "finisher_min_parts": 2}
    return {
        "supported": supported,
        "finisher_enabled": bool(prefs.finisher_enabled),
        "finisher_text": prefs.finisher_text,
        "finisher_delay_seconds": prefs.finisher_delay_seconds,
        "finisher_min_parts": prefs.finisher_min_parts or 2,
    }


__all__ = ["FINISHER_FIELDS", "PrefsChange", "PrefsRefused", "apply", "finisher_view", "takes_finisher"]
