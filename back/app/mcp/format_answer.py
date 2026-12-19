"""The formatter result: saved text, its charge and revised queued delivery prices."""

from typing import Any, Optional

def answer(prepared: Any, action: str, texts: list[Optional[str]], kept: int, charged: bool, publication_prices=()) -> dict:
    final = [t if t is not None else s.text for s, t in zip(prepared.slots, texts)]
    body: dict[str, Any] = {
        "action": action,
        "changed": any(t is not None for t in texts),
        "credits_charged": prepared.price if charged else 0,
    }
    if prepared.post_id is None:
        body["text"] = final[0]
    else:
        from app.mcp.links import draft_url

        body["post_id"] = str(prepared.post_id)
        body["parts"] = [t for s, t in zip(prepared.slots, final) if s.where[0] == "main"]
        versions: dict[str, list[str]] = {}
        for slot, text in zip(prepared.slots, final):
            if slot.where[0] != "main":
                versions.setdefault(slot.where[1], []).append(text)
        if versions:
            body["versions"] = [{"connection_id": k, "parts": v} for k, v in versions.items()]
        body["url"] = draft_url(prepared.post_id)
    if publication_prices:
        body["publication_prices"] = list(publication_prices)
    if kept:
        body["kept_over_limit"] = kept
        body["note"] = ("Formatted, some texts would pass their network's limit, so they stay as they were."
                        if kept > 1 else "Formatted, one text would pass its network's limit, so it stays as it was.")
    return body
