"""The user's default AI models over MCP and the API (``services/model_choice``): the text, image and
video model everything is made with when a request names none, in every AI app, the API and Postory itself.

* :func:`run_set` is ``set_default_models``: set one or more by id or name, ``"default"`` gives one back to Postory's
  own; with nothing sent it only reads.
* :func:`keeps` and :func:`keep` make a model the user named for one image, video or post theirs from then on, as a pick
  in Postory does: not with ``model_once``, and never for an API key or REST call (an automation's model is its own).
"""

from __future__ import annotations

import logging
from typing import Any, Mapping, Optional

from app.mcp.errors import McpFailure
from app.services import model_choice
from app.services.model_choice import IMAGE, KINDS, TEXT, VIDEO

logger = logging.getLogger(__name__)

#: The value that gives a kind back to Postory's own default.
RESET = "default"


def keeps(caller, request: Mapping[str, Any]) -> bool:
    """Whether the model ``request`` names becomes the user's default."""
    return bool(request.get("model")) and not request.get("model_once") and caller.created_via != "api"


def keep(user_id, **picked: Optional[str]) -> dict:
    """Remember the models named; ``{"new_default_models": {kind: name}}`` for those this changed, else ``{}``. Called
    once the thing is started and its session closed: a failed save is logged, never the started run's failure."""
    from app.database import SessionLocal

    try:
        changed = model_choice.remember(user_id, **{k: v for k, v in picked.items() if v})
        if not changed:
            return {}
        db = SessionLocal()
        try:
            return {"new_default_models": {kind: model_choice.label(kind, model, db) for kind, model in changed.items()}}
        finally:
            db.close()
    except Exception:
        logger.exception("[MCP] the models named were not saved user=%s", user_id)
        return {}


def _choices(db, kind: str) -> list[dict]:
    if kind == TEXT:
        return [{"slug": slug, "name": name} for slug, name in model_choice.text_rows(db).items()]
    if kind == IMAGE:
        from app.services.images.models import IMAGE_MODELS

        return [{"slug": m.id, "name": m.label} for m in IMAGE_MODELS.values()]
    from app.services.videos.models import VIDEO_MODELS

    return [{"slug": m.id, "name": m.label} for m in VIDEO_MODELS.values()]


def _app_default(db, kind: str) -> str:
    if kind == TEXT:
        from app.services.reference import references_with_default

        return references_with_default(db)["default_model_slug"]
    if kind == IMAGE:
        from app.services.images.models import default_model_id

        return default_model_id()
    from app.services.videos.models import DEFAULT_MODEL

    return DEFAULT_MODEL


def current(db, preferences: Any) -> dict[str, dict]:
    """``{kind: {id, name, chosen}}`` in force now; ``chosen``: the user's own choice, not Postory's default."""
    text = model_choice.text_option(db, preferences)
    mine = {TEXT: text["slug"] if text else None, IMAGE: model_choice.image(preferences),
            VIDEO: model_choice.video(preferences)}
    out = {}
    for kind in KINDS:
        model = mine[kind] or _app_default(db, kind)
        out[kind] = {"id": model, "name": model_choice.label(kind, model, db), "chosen": mine[kind] is not None}
    return out


def run_set(caller, **sent: Optional[str]) -> dict:
    """``set_default_models``. Worker thread."""
    from app.database import SessionLocal
    from app.mcp import claude_catalog
    from app.mcp.generation_options import pick
    from app.models.user import User

    given = {kind: value.strip() for kind, value in sent.items() if value is not None}
    if blank := next((kind for kind, value in given.items() if not value), None):
        raise McpFailure(f"{blank} is blank: name a model, \"{RESET}\" for Postory's own, or leave it out.",
                         code="invalid_argument", field=blank)
    claude = bool(getattr(caller, "claude_host", False))
    if claude and (IMAGE in given or VIDEO in given):
        raise claude_catalog.refusal("generate_video" if VIDEO in given else "generate_image")
    db = SessionLocal()
    try:
        picked = {kind: None if value.casefold() == RESET else pick(_choices(db, kind), value, kind)["slug"]
                  for kind, value in given.items()}
    finally:
        db.close()
    if picked:
        model_choice.remember(caller.user_id, **picked)
    db = SessionLocal()
    try:
        row = db.query(User.agent_preferences).filter(User.id == caller.user_id).one_or_none()
        if row is None:
            raise McpFailure("Postory account not found.", code="not_found")
        models = current(db, row[0])
        return {"default_models": {kind: models[kind] for kind in ((TEXT,) if claude else KINDS)}}
    finally:
        db.close()


__all__ = ["RESET", "current", "keep", "keeps", "run_set"]
