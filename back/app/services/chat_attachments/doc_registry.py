"""The chat state's documents: ``chat_documents``, apart from the photo registry.

A document is material to write from, never a post's media: no photo path (vision reads, a post's
photos, a video's frames) may ever take one, so documents keep their own list and their own numbers
("document 1"), never ``chat_photos``'. Each entry is ``{n, id, name, pages, chars, mime, expires_at}``; its
text stays on its ``chat_attachments`` row (read by ``read_document`` and the writers' brief, never put in
the state: up to 120 000 characters a document). A deleted one is in ``chat_photos_removed`` like a photo.

Written by ``dispatch_turn`` (:func:`documents_delta`); this turn's ids ride its ``_turn_meta`` as
``documents``, so the bubble keeps them across reloads.
"""

from __future__ import annotations

from typing import Any, Optional

from app.services.chat_attachments import registry

DOCUMENTS_KEY = "chat_documents"
#: On a turn's ``_turn_meta`` (and the turn record): the ids of the documents it sent.
META_KEY = "documents"
#: The most documents one message may send.
MAX_DOCUMENTS_PER_TURN = 5


def documents(state: Optional[Any]) -> list[dict]:
    entries = state.get(DOCUMENTS_KEY) if state is not None and hasattr(state, "get") else None
    return [e for e in entries if isinstance(e, dict) and e.get("id")] if isinstance(entries, list) else []


def live(state: Optional[Any]) -> list[dict]:
    """The chat's documents still there: not deleted, not past their days."""
    gone = registry.removed_ids(state)
    return [e for e in documents(state) if str(e["id"]) not in gone and not registry.expired(e)]


def by_number(state: Optional[Any], n: int) -> Optional[dict]:
    return next((e for e in live(state) if e.get("n") == n), None)


def meta_ids(meta: dict) -> list[str]:
    ids = meta.get(META_KEY) if isinstance(meta, dict) else None
    return [str(i) for i in ids] if isinstance(ids, list) else []


def this_turn_ids(state: Optional[Any]) -> list[str]:
    return meta_ids(registry.turn_meta(state))


def documents_delta(state: Optional[dict], rows: list) -> dict:
    """The registry with this turn's documents new to the chat, numbered after the chat's last one."""
    entries = documents(state)
    known = {str(e["id"]) for e in entries}
    next_n = max((int(e.get("n") or 0) for e in entries), default=0) + 1
    added = []
    for row in rows:
        if str(row.id) in known:
            continue
        known.add(str(row.id))
        added.append({
            "n": next_n, "id": str(row.id), "name": row.file_name or f"Document {next_n}", "pages": row.page_count,
            "chars": len(row.text_content or ""), "mime": row.mime_type,
            "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        })
        next_n += 1
    return {DOCUMENTS_KEY: [*entries, *added]} if added else {}


def resolve(state: Optional[Any], ids: list[str]) -> list[dict]:
    """A bubble's documents as the API shows them: ``{id, n, name, pages, chars, expired}``; a deleted one leaves."""
    known = {str(e["id"]): e for e in documents(state)}
    gone = registry.removed_ids(state)
    out = []
    for doc_id in ids:
        entry = known.get(doc_id)
        if entry is None or doc_id in gone:
            continue
        out.append({"id": doc_id, "n": entry.get("n"), "name": entry.get("name") or "", "pages": entry.get("pages"),
                    "chars": entry.get("chars") or 0, "expired": registry.expired(entry)})
    return out


def label(entry: dict) -> str:
    """``document 2 · brief.pdf · 12 pages · 31k characters`` — how a model is told of one."""
    size = f"{entry['pages']} pages · " if entry.get("pages") else ""
    chars = int(entry.get("chars") or 0)
    return f"document {entry.get('n')} · {entry.get('name') or 'untitled'} · {size}{chars // 1000 or 1}k characters"


async def load_texts(state: Any, numbers: list[int]) -> dict[int, str]:
    """The stored text of the chat's live documents ``numbers``, by number (the chat's owner's rows only), read in
    its own session off the event loop."""
    from app.services.loop_safe_locks import run_off_loop

    wanted = {str(e["id"]): int(e["n"]) for e in live(state) if e.get("n") in set(numbers)}
    owner = state.get("_user_id") if hasattr(state, "get") else None
    if not wanted or not owner:
        return {}
    texts = await run_off_loop(_texts, str(owner), list(wanted))
    return {wanted[i]: text for i, text in texts.items()}


def _texts(owner: str, ids: list[str]) -> dict[str, str]:
    from uuid import UUID

    from app.database import SessionLocal
    from app.models.chat_attachment import ChatAttachment

    db = SessionLocal()
    try:
        rows = db.query(ChatAttachment.id, ChatAttachment.text_content).filter(
            ChatAttachment.id.in_([UUID(i) for i in ids]), ChatAttachment.user_id == UUID(owner),
            ChatAttachment.status == "uploaded",
        ).all()
        return {str(row.id): row.text_content for row in rows if row.text_content}
    finally:
        db.rollback()
        db.close()
