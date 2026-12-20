"""The AI models a user chose: one for text, one for images, one for videos.

A model the user picks in the app, or names to the chat or to an AI app, is theirs until they choose another, on
every surface: what nobody named a model for is made with it. Kept in ``users.agent_preferences["ai_models"]``
(``{"text": slug, "image": id, "video": id}``, each only once chosen), so one row answers the web, the chat, the MCP
server and the API.

Read it by :func:`image`, :func:`video` and :func:`text_option`: a model that can't run now (retired, switched off, its
provider off) reads as none, and the app's default makes the thing; the choice itself stays. Written by
:func:`remember` (its own short transaction) and the settings page's route (``creator_settings``), both through
:func:`checked`. A request of the API naming a model chooses for itself alone: an automation never moves what the user
picked; it changes the choice by its own operation (``mcp/model_defaults``).
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

from app.agents.slug_compat import normalize_model_slug

KEY = "ai_models"
TEXT, IMAGE, VIDEO = KINDS = ("text", "image", "video")


def stored(preferences: Any) -> dict[str, str]:
    """``{kind: id}`` as kept, whether or not it can run now."""
    value = preferences.get(KEY) if isinstance(preferences, Mapping) else None
    if not isinstance(value, Mapping):
        return {}
    return {kind: value[kind] for kind in KINDS if isinstance(value.get(kind), str) and value[kind]}


def image(preferences: Any) -> Optional[str]:
    """The image model they chose, when it draws now."""
    from app.services.images.models import IMAGE_MODELS

    chosen = stored(preferences).get(IMAGE)
    return chosen if chosen in IMAGE_MODELS else None


def video(preferences: Any) -> Optional[str]:
    """The video model they chose, when it runs now; a retired one's stand-in."""
    from app.services.videos.models import VIDEO_MODELS, retired

    chosen = stored(preferences).get(VIDEO)
    if chosen and (gone := retired(chosen)) is not None:
        chosen = gone[1]
    return chosen if chosen in VIDEO_MODELS else None


def text_rows(db) -> dict[str, str]:
    """``{slug: name}`` of the text models a user may pick now, in the menu's order."""
    from app.models.reference import AIModel
    from app.services.llm import local_ai

    rows = (db.query(AIModel.slug, AIModel.name)
            .filter(AIModel.is_disabled.is_(False), AIModel.provider.isnot(None), AIModel.api_name.isnot(None))
            .order_by(AIModel.order).all())
    return {**{slug: name for slug, name in rows}, **{r["slug"]: r.get("name") or r["slug"] for r in local_ai.virtual_rows()}}


def text_option(db, preferences: Any) -> Optional[dict]:
    """The text model they chose as a chat keeps it (``{slug, name, picked: True}``), when it is offered now."""
    chosen = normalize_model_slug(stored(preferences).get(TEXT))
    if not chosen:
        return None
    name = text_rows(db).get(chosen)
    return {"slug": chosen, "name": name, "picked": True} if name else None


def label(kind: str, model_id: str, db=None) -> str:
    """The model's name, as the menus show it."""
    if kind == IMAGE:
        from app.services.images.models import model_label
        return model_label(model_id)
    if kind == VIDEO:
        from app.services.videos.models import model_label as video_label
        return video_label(model_id) or model_id
    return (text_rows(db).get(model_id) if db is not None else None) or model_id


def checked(db, picked: Mapping[str, Optional[str]]) -> dict[str, Optional[str]]:
    """``picked`` as it is kept: a known model's id, None to go back to the app's default. ``ValueError(kind)`` for a
    model this user can't choose now."""
    from app.services.images.models import IMAGE_MODELS
    from app.services.videos.models import VIDEO_MODELS

    out: dict[str, Optional[str]] = {}
    for kind, value in picked.items():
        wanted = (value or "").strip() or None
        if kind == TEXT:
            wanted = normalize_model_slug(wanted)
        if wanted is not None and wanted not in (
                IMAGE_MODELS if kind == IMAGE else VIDEO_MODELS if kind == VIDEO else text_rows(db)):
            raise ValueError(kind)
        out[kind] = wanted
    return out


def remember(user_id, **picked: Optional[str]) -> dict[str, Optional[str]]:
    """Keep the models the user chose (``image="…"``; None: the app's default again) and answer the kinds this changed,
    ``{kind: id}``. A model not offered now is left out, never an error: the thing it was named for is already made."""
    from app.database import SessionLocal
    from app.models.user import User

    db = SessionLocal()
    try:
        keep: dict[str, Optional[str]] = {}
        for kind, value in picked.items():
            try:
                keep.update(checked(db, {kind: value}))
            except ValueError:
                continue
        user = db.query(User).filter(User.id == user_id).with_for_update().one_or_none() if keep else None
        if user is None:
            return {}
        before = stored(user.agent_preferences)
        changed = {kind: value for kind, value in keep.items() if before.get(kind) != value}
        if changed:
            after = {kind: value for kind, value in {**before, **changed}.items() if value}
            user.agent_preferences = {**(user.agent_preferences or {}), KEY: after}
            db.commit()
        return changed
    finally:
        db.close()


__all__ = ["IMAGE", "KEY", "KINDS", "TEXT", "VIDEO", "checked", "image", "label", "remember", "stored",
           "text_option", "text_rows", "video"]
