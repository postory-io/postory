"""Which archive rows on the Data page were sent through a connected AI app.

The archive knows nothing about how a post was written — it is what X sent
back. The two delivery tables DO: ``publish_tasks`` and ``scheduled_posts``
each carry ``created_via`` and ``mcp_grant_id`` beside the ``platform_post_id``
the platform returned. So provenance is a **read-time join on the platform
id**, not a column on the archive: no migration, nothing to backfill, and a row
re-imported from the provider keeps its chip.

The keys added are exactly the ones ``services/posts/serialize.py`` already
emits for drafts — ``created_via``, ``mcp_client_kind`` and ``mcp_client_label``
(``services/mcp_client_names``) — so the frontend
chip (``front/src/components/post/ViaAiAppChip.tsx``) is one contract across
the drafts list, the calendar and this page.

Three things are load-bearing:

* **Scoped by ``user_id``, never by ``social_connection_id``.**
  ``publish_tasks.social_connection_id`` is ``ondelete="SET NULL"`` (it is the
  per-cycle publish meter and must survive a disconnect), so an account that
  was disconnected and reconnected would silently lose the provenance of every
  post it had already delivered. The connection's owner is the stable scope.
* **Only an agent's ``created_via`` is emitted** (``mcp``, ``api`` —
  ``services.posts.provenance``), as the row holds it. Every other provenance (web,
  chat, duplicate, session) adds no key at all, so nothing downstream sees a
  new field and no future provenance inherits the chip by accident. The filter
  is in SQL, so the page reads only the rows it can use.
* **One round trip per table, whatever the page size** (up to 50 rows), plus
  the one query ``mcp_client_names`` already spends resolving names for the
  whole page.

Thread parts are matched too: ``writeback`` files parts 2..n of a thread as
their OWN archive rows, whose ids live in the delivery's ``platform_post_ids``
list and never in its scalar ``platform_post_id``. Without the JSONB half of
the predicate part 1 would carry the chip and the rest of the same thread would
not, on the same screen.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional
from uuid import UUID

from sqlalchemy import Text, cast, func, or_
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session

from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.services.posts.provenance import agent_write_clause
from app.services.mcp_client_names import client_identity_for_grant, identity_fields, prime_client_names

#: Both delivery tables, in precedence order. A direct publish and a schedule
#: cannot both own one platform id in practice; if they ever did, the direct
#: row is the one that actually made the call.
_DELIVERY_MODELS = (PublishTask, ScheduledPost)

_UNSET = object()


def _answer_targets(items: Iterable[dict]) -> dict[str, list[dict]]:
    """``received_replies``: the row is SOMEONE ELSE'S reply.

    What the user sent through an AI app is their answer to it, which the
    serialiser nests as ``my_answer`` — so the keys go on that dict and the
    chip lands inside the answer block rather than on the incoming reply,
    which Postory never wrote.
    """
    out: dict[str, list[dict]] = {}
    for item in items:
        answer = item.get("my_answer") if isinstance(item, dict) else None
        if isinstance(answer, dict) and answer.get("id"):
            out.setdefault(str(answer["id"]), []).append(answer)
    return out


def _item_targets(items: Iterable[dict]) -> dict[str, list[dict]]:
    """``posts`` / ``replies``: the archive row IS the thing that was sent."""
    out: dict[str, list[dict]] = {}
    for item in items:
        if isinstance(item, dict) and item.get("id"):
            out.setdefault(str(item["id"]), []).append(item)
    return out


def _mcp_deliveries(
    db: Session, user_id: UUID, ids: list[str]
) -> dict[str, tuple[Optional[UUID], str]]:
    """``{platform_post_id: (grant id or None, created_via)}`` — one query per table.

    A grant of ``None`` is a real answer, not a miss: ``mcp_grant_id`` is
    ``SET NULL``, so a delivery outlives the connector that asked for it and
    reads as the unnamed "via AI app". A row that does name its grant wins over
    one that does not.
    """
    out: dict[str, tuple[Optional[UUID], str]] = {}
    wanted = set(ids)
    id_array = cast(ids, ARRAY(Text))
    for model in _DELIVERY_MODELS:
        rows = (
            db.query(
                model.platform_post_id,
                model.platform_post_ids,
                model.mcp_grant_id,
                model.created_via,
            )
            .filter(
                model.user_id == user_id,
                agent_write_clause(model.created_via),
                or_(
                    model.platform_post_id.in_(ids),
                    # The thread's parts 2..n — see the module docstring.
                    func.jsonb_exists_any(model.platform_post_ids, id_array),
                ),
            )
            .all()
        )
        for scalar_id, part_ids, grant_id, via in rows:
            for pid in [scalar_id, *(part_ids or [])]:
                if pid is None or pid not in wanted:
                    continue
                previous = out.get(pid, _UNSET)
                if previous is _UNSET or (previous[0] is None and grant_id is not None):
                    out[pid] = (grant_id, via)
    return out


def stamp_content_page(
    db: Session, connection: Any, stream: str, page: dict
) -> dict:
    """Add ``created_via`` / ``mcp_client_kind`` / ``mcp_client_label`` to the AI-app items of a page.

    Takes the dict ``x_data.read.list_content`` returned and mutates the
    matching items in place (returning it too, so it can wrap the call). Called
    from the route, not from the serialisers: ``content.list_content`` and
    ``received_read.list_content`` take a model row and return a dict, and that
    row-purity is worth keeping — the route is also the one seam that sees
    every stream, since ``content.list_content`` delegates ``received_replies``
    to the other module.
    """
    items = page.get("items") or []
    targets = (
        _answer_targets(items)
        if stream == "received_replies"
        else _item_targets(items)
    )
    if not targets:
        return page
    deliveries = _mcp_deliveries(db, connection.user_id, list(targets))
    if not deliveries:
        return page
    # One query for every name on the page, then a cache read per row.
    prime_client_names(db, {grant_id for grant_id, _via in deliveries.values()})
    for pid, (grant_id, via) in deliveries.items():
        who = identity_fields(client_identity_for_grant(db, grant_id), prefix="mcp_")
        for target in targets.get(pid, ()):
            target["created_via"] = via
            target.update(who)
    return page
