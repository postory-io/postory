"""The user's post labels (the app's tags) in AI apps and the public API:
``list_labels`` / ``GET /api/v1/labels``,
``save_label`` / ``POST /labels`` and ``PATCH /labels/{label}``, ``delete_label`` /
``DELETE /labels/{label}``.

A label is named by its id or its name (any case). The writes are the web's own,
``services/post_labels.py`` (its cap, name rules, palette and refusal codes:
``label_name_taken`` with ``label_id``, ``label_limit_reached``,
``label_name_invalid``); ``create_draft`` / ``update_draft`` put labels on a post
by name. Deleting a label leaves every post that carried it: posts stay.
"""

from __future__ import annotations

from typing import Annotated, Literal, Optional
from uuid import UUID

from pydantic import Field

from app.mcp.errors import McpFailure
from app.models.post_label import DEFAULT_LABEL_COLOR, LABEL_COLORS, MAX_LABEL_NAME_CHARS, MAX_LABELS_PER_USER

#: ``label``: a label's id, or its name (any case).
LabelRef = Annotated[str, Field(min_length=1, max_length=max(36, MAX_LABEL_NAME_CHARS))]
LabelName = Annotated[str, Field(min_length=1, max_length=MAX_LABEL_NAME_CHARS)]
#: The palette tokens a label takes (``models/post_label.LABEL_COLORS``).
LabelColor = Literal[LABEL_COLORS]  # type: ignore[valid-type]


def entry(label) -> dict:
    return {"id": str(label.id), "name": label.name, "color": label.color}


def find(db, user_id, wanted: str):
    """The user's label ``wanted`` names (its id, else its name in any case), or
    ``not_found`` listing the user's labels. Another user's is never found."""
    from app.services import post_labels

    value = (wanted or "").strip()
    if not value:
        raise McpFailure("label is blank: give a label's id or name.", code="invalid_argument", field="label")
    label = None
    try:
        label_id = UUID(value)
    except ValueError:
        label_id = None
    if label_id is not None:
        label = next((lab for lab in post_labels.list_labels(db, user_id) if lab.id == label_id), None)
    if label is None:
        label = post_labels.find_by_name(db, user_id, value)
    if label is None:
        raise McpFailure(
            "No label of this user has that id or name.",
            code="not_found",
            labels=[entry(lab) for lab in post_labels.list_labels(db, user_id)],
        )
    return label


def _session():
    from app.database import SessionLocal

    return SessionLocal()


def run_list(caller) -> dict:
    """``list_labels``: every label of the user by name, the palette and the cap. Worker thread."""
    from app.services import post_labels

    db = _session()
    try:
        items = [entry(lab) for lab in post_labels.list_labels(db, caller.user_id)]
        return {"labels": items, "count": len(items), "colors": list(LABEL_COLORS),
                "default_color": DEFAULT_LABEL_COLOR, "limit": MAX_LABELS_PER_USER}
    finally:
        db.close()


def run_save(caller, label: Optional[str], name: Optional[str], color: Optional[str]) -> dict:
    """``save_label``: a new label when ``label`` is None (``name`` needed, ``color``
    default ``idle``), else rename and/or recolour the one it names. Worker thread."""
    from app.mcp.gates import require_writer
    from app.services import post_labels

    db = _session()
    try:
        user = require_writer(db, caller)
        if label is None:
            if name is None:
                raise McpFailure("A new label needs a name.", code="invalid_argument", field="name")
            saved = post_labels.create_label(db, user.id, name, color)
            return {"label": entry(saved), "created": True}
        found = find(db, user.id, label)
        if name is None and color is None:
            raise McpFailure("Give name or color to change.", code="invalid_argument")
        saved = post_labels.update_label(db, user.id, found.id, name=name, color=color)
        return {"label": entry(saved), "created": False}
    finally:
        db.close()


def run_delete(caller, label: str) -> dict:
    """``delete_label``: the label ``label`` names; it leaves every post that carried
    it (``removed_from_posts`` counts them), the posts stay. Worker thread."""
    from app.mcp.gates import require_writer
    from app.models.post_label import PostLabelLink
    from app.services import post_labels

    db = _session()
    try:
        user = require_writer(db, caller)
        found = find(db, user.id, label)
        brief = entry(found)
        carried = db.query(PostLabelLink.post_id).filter(PostLabelLink.label_id == found.id).count()
        post_labels.delete_label(db, user.id, found.id)
        return {**brief, "deleted": True, "removed_from_posts": carried}
    finally:
        db.close()


__all__ = ["LabelColor", "LabelName", "LabelRef", "entry", "find", "run_delete", "run_list", "run_save"]
