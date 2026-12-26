"""The quiet "Your account data" chip: which reply read the user's own account data.

A Studio turn that read the user's numbers, top posts or received replies
(``agents/tools/account_data.record_sources`` — the consultant's data tools and
the CREATE pipeline's ``top`` / ``received`` history modes) appends one entry
to ``state["_account_sources_log"]``, stamped with the wall-clock time of the
read. Each entry is bound here to the earliest agent message at or after its
stamp — that turn's reply — the way ``detail._attach_kb_sources`` binds web
sources, so every reply keeps its own chip across later turns. Entries that
land on the same reply merge, one per named span. Only what was read is shown (an account, a kind,
a span, a count, when its data was last refreshed), never the data itself.
"""

from __future__ import annotations

from typing import Optional

from app.schemas.session import AccountSourceRef, ChatMessage, MessageType

SOURCES_LOG_KEY = "_account_sources_log"
_KINDS = ("performance", "top_posts", "received_replies")


def _refs(raw) -> list[AccountSourceRef]:
    refs: list[AccountSourceRef] = []
    for s in raw or []:
        if not isinstance(s, dict) or s.get("kind") not in _KINDS or not s.get("account_id"):
            continue
        refs.append(AccountSourceRef(
            account_id=str(s["account_id"]),
            platform=s.get("platform"),
            username=s.get("username"),
            kind=s["kind"],
            days=int(s.get("days") or 0) or None,
            since=s["since"] if isinstance(s.get("since"), str) else None,
            until=s["until"] if isinstance(s.get("until"), str) else None,
            count=int(s["count"]) if isinstance(s.get("count"), int) else None,
            refreshed_at=s["refreshed_at"] if isinstance(s.get("refreshed_at"), str) else None,
        ))
    return refs


def attach_account_sources(messages: list[ChatMessage], state) -> list[ChatMessage]:
    """Each logged read's sources on the reply it grounded; a new list, copies only."""
    log = (state or {}).get(SOURCES_LOG_KEY) or []
    if not log:
        return messages
    out = list(messages)
    bound: dict[int, list[AccountSourceRef]] = {}
    for entry in log:
        ts = entry.get("ts") if isinstance(entry, dict) else None
        if ts is None:
            continue
        target: Optional[int] = next(
            (i for i, m in enumerate(out)
             if m.type == MessageType.agent and m.timestamp.timestamp() >= ts),
            None,
        )
        refs = _refs(entry.get("sources"))
        if target is None or not refs:
            continue
        seen = bound.setdefault(target, [])
        for ref in refs:
            if not any((r.account_id, r.kind, r.since, r.until) == (ref.account_id, ref.kind, ref.since, ref.until)
                       for r in seen):
                seen.append(ref)
    for index, refs in bound.items():
        out[index] = out[index].model_copy(update={"account_sources": refs})
    return out


__all__ = ["attach_account_sources"]
