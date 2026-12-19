"""One ``@`` namespace per user: their elements and their tool connectors (
decision 5).

* An element's slug is never a catalog connector's slug (``notion``, taken or not) nor one of the
  user's connections' (:func:`taken_by_connector`; ``services/elements`` refuses it with
  ``element_slug_taken_by_connector`` and steps past it when it derives one).
* A connection's ``@slug`` is chosen once, at connect (:func:`allocate_chat_slug`): each candidate —
  its base, the base with 4 hex digits of its id, then ``-2``, ``-3``… — is checked against the
  catalog, the user's other connections and their elements, and the first free one is stored in
  ``tool_connections.chat_slug``. It is never recomputed, so deleting or renaming an element never
  moves a connector's ``@``.
* Every write here runs under the user's one advisory lock (:func:`lock`: the media library's,
  which element writes already hold), kept to the commit; ``uq_tool_connections_user_chat_slug``
  is the second guard.
* :func:`resolve_at` reads a text's ``@slug``s: an element of the user's first, else a connector.

Columns only: no connection row with its encrypted secrets is loaded (safe in the agent-worker role).
"""

from __future__ import annotations

import uuid
from typing import Iterator, Optional

from sqlalchemy.orm import Session

from app.services.at_tokens import token_slugs


def lock(db: Session, user_id: uuid.UUID | str) -> None:
    """The user's namespace lock, held until the transaction ends (the media library's lock)."""
    from app.services.media_library import _lock_library

    _lock_library(db, uuid.UUID(str(user_id)))


def catalog_slugs() -> set[str]:
    from app.services.tool_connectors import catalog

    return {entry.slug for entry in catalog.CATALOG}


def connector_slugs(db: Session, user_id: uuid.UUID | str, *, exclude: Optional[uuid.UUID] = None) -> set[str]:
    """The user's connections' stored ``@slug``s (``exclude``: not this connection's)."""
    from app.models.tool_connector import ToolConnection

    query = db.query(ToolConnection.chat_slug).filter(
        ToolConnection.user_id == uuid.UUID(str(user_id)))
    if exclude is not None:
        query = query.filter(ToolConnection.id != exclude)
    return {row[0] for row in query.all()}


def element_slugs(db: Session, user_id: uuid.UUID | str) -> set[str]:
    from app.models.element import Element

    return {row[0] for row in db.query(Element.slug).filter(Element.user_id == uuid.UUID(str(user_id))).all()}


def taken_by_connector(db: Session, user_id: uuid.UUID | str, slug: str) -> bool:
    """Whether ``slug`` is a catalog connector's or one of the user's connections' ``@slug``."""
    return slug in catalog_slugs() or slug in connector_slugs(db, user_id)


def _candidates(base: str, connection_id: uuid.UUID) -> Iterator[str]:
    from app.agents.shared.tool_connectors import SLUG_MAX

    yield base
    yield f"{base[:SLUG_MAX - 5].rstrip('-')}-{connection_id.hex[:4]}"
    n = 2
    while True:
        suffix = f"-{n}"
        yield f"{base[:SLUG_MAX - len(suffix)].rstrip('-')}{suffix}"
        n += 1


def allocate_chat_slug(db: Session, user_id: uuid.UUID | str, *, provider_slug: str, name: str,
                       connection_id: uuid.UUID) -> str:
    """The first free ``@slug`` for a connection (module docstring). The caller holds :func:`lock`
    and stores the result in the same transaction."""
    from app.agents.shared.tool_connectors import base_slug
    from app.services.tool_connectors import catalog

    own = provider_slug if provider_slug != catalog.CUSTOM else None
    taken = (catalog_slugs() - {own}) | connector_slugs(db, user_id, exclude=connection_id) | element_slugs(db, user_id)
    return next(c for c in _candidates(base_slug(provider_slug, name), connection_id) if c not in taken)


def resolve_at(db: Session, user_id: uuid.UUID | str, text: str, *,
               connections: Optional[list] = None) -> tuple[list, list[str]]:
    """What ``text``'s ``@slug``s name, in the order named: ``(elements, connector ids)``. A slug is
    the user's element when they have one by it, else their usable connector's; any other is text.
    ``connections``: the user's ``tool_connectors.load`` rows when the caller has them."""
    from app.agents.shared import tool_connectors as tc
    from app.models.element import Element

    slugs = token_slugs(text)
    if not slugs:
        return [], []
    rows = db.query(Element).filter(Element.user_id == uuid.UUID(str(user_id)), Element.slug.in_(slugs)).all()
    by_slug = {row.slug: row for row in rows}
    elements = [by_slug[s] for s in slugs if s in by_slug]
    rows = tc.load(db, user_id) if connections is None else connections
    return elements, tc.named_ids(rows, text, taken=by_slug)


__all__ = [
    "allocate_chat_slug", "catalog_slugs", "connector_slugs", "element_slugs",
    "lock", "resolve_at", "taken_by_connector",
]
