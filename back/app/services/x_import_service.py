"""Façade over the X data archive, kept for ``x_import_mcp``.

Everything that used to live here — the import walk, the classifier, the
inserts, the serialisers — moved into ``app.services.x_data`` when the archive
became the product's own store. The MCP
server reads the archive through ``x_import_mcp``, which imports the two item
serialisers by their old names; they are re-exported here so that module (and
anything else still spelling the old import) keeps working unchanged.

New code imports from ``app.services.x_data`` directly.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.orm import Session

from app.services.x_data.read import (  # noqa: F401 — the re-exported surface
    list_content,
    serialize_post as _content_base_dict,
    serialize_reply as _reply_dict,
)

__all__ = ["_content_base_dict", "_reply_dict", "list_imported_content"]


def list_imported_content(
    db: Session, connection_id: UUID, limit: int = 200, offset: int = 0
) -> dict:
    """Legacy offset-paged view of both streams at once.

    The owner endpoints use ``x_data.read.list_content`` (keyset, one stream);
    this stays for callers that still want both halves in one dict.
    """
    from sqlalchemy import func

    from app.models.x_import import XImportedPost, XImportedReply

    def _page(model, serialize) -> tuple[int, list[dict]]:
        base = db.query(model).filter(model.social_connection_id == connection_id)
        total = base.with_entities(func.count(model.id)).scalar() or 0
        rows = (
            base.order_by(model.posted_at.desc().nulls_last(), model.created_at.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )
        return total, [serialize(row) for row in rows]

    posts_total, posts = _page(XImportedPost, _content_base_dict)
    replies_total, replies = _page(XImportedReply, _reply_dict)
    return {
        "posts": posts,
        "replies": replies,
        "posts_total": posts_total,
        "replies_total": replies_total,
    }
