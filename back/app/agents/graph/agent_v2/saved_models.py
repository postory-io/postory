"""The models the user names in the chat become theirs (``services/model_choice``).

* :func:`named` reads what one done action was told to be made with: a text model of create, edit and thread, an image's,
  a video's — only a model the user's words name (a model a skill or the agent took on its own has no ``model_words``),
  never one for this once (``model_once``), and only in a turn whose words choose settings (``named_settings.by_words``:
  no other app's turn) and that is no feed's.
* :func:`keep` saves them once the batch is over and answers the reply's line; two models of one kind in a batch (a
  comparison) choose neither.
* :func:`run_default_model` is ``manage set_default_model``: a switch with nothing to make, through MCP's
  ``set_default_models``.

A saved text model is this chat's from its next turn (``MODEL_NEXT_KEY``, put in place by ``agent_runner``): the running
turn's own ``models`` is what it is billed by.
"""

from __future__ import annotations

import logging
from functools import partial
from typing import Any, AsyncIterator, Iterable, Optional

from app.agents.graph.agent_v2.actions import CreateAction, EditAction, ImageAction, ManageAction, ThreadAction, VideoAction
from app.agents.graph.agent_v2.adapters import ActionResult
from app.agents.shared.constants import MODEL_NEXT_KEY
from app.services import model_choice
from app.services.model_choice import IMAGE, TEXT, VIDEO

logger = logging.getLogger(__name__)

_WORDS = {TEXT: "your posts are written with {}", IMAGE: "your images are made with {}", VIDEO: "your videos are made with {}"}


def named(state: Any, action: Any) -> list[tuple[str, str]]:
    """``[(kind, model id)]`` the user's words named for ``action``, whose settings are still the state's."""
    from app.agents.action_settings import action_image, action_model_slug
    from app.agents.graph.agent_v2.named_settings import by_words, video_named
    from app.agents.shared.state_helpers import FEED_ITEM_KEY

    if not by_words(state) or state.get(FEED_ITEM_KEY):
        return []
    out: list[tuple[str, Optional[str]]] = []
    if isinstance(action, (CreateAction, EditAction, ThreadAction)) and action.model.strip() and not action.model_once:
        out.append((TEXT, action_model_slug(state)))
    ask = action.image if isinstance(action, CreateAction) else action if isinstance(action, ImageAction) else None
    if ask is not None and ask.model.strip() and ask.model_words.strip() and not ask.model_once:
        out.append((IMAGE, action_image(state).get("model")))
    if isinstance(action, VideoAction) and action.model.strip() and action.model_words.strip() and not action.model_once:
        out.append((VIDEO, video_named(state, action).get("model")))
    return [(kind, model) for kind, model in out if model]


def _remember(user_id: str, picked: dict[str, str]) -> tuple[dict[str, str], Optional[dict]]:
    """``({kind: name} of what changed, the chat's next text model)``."""
    from app.database import SessionLocal

    changed = model_choice.remember(user_id, **picked)
    if not changed:
        return {}, None
    db = SessionLocal()
    try:
        names = {kind: model_choice.label(kind, model, db) for kind, model in changed.items()}
        return names, model_choice.text_option(db, {model_choice.KEY: changed})
    finally:
        db.close()


def line_of(names: dict[str, str]) -> str:
    said = [_WORDS[kind].format(names[kind]) for kind in model_choice.KINDS if kind in names]
    return f"From now on {' and '.join(said)}, until you pick another model." if said else ""


async def keep(state: Any, picks: Iterable[tuple[str, str]]) -> str:
    """Save the batch's ``picks`` as the user's; the line that says so, '' when nothing changed. A failed save never
    fails what was made (logged)."""
    from app.agents.graph.reply_language import localize_reply
    from app.services.loop_safe_locks import run_off_loop

    models: dict[str, set[str]] = {}
    for kind, model in picks:
        models.setdefault(kind, set()).add(model)
    picked = {kind: next(iter(ids)) for kind, ids in models.items() if len(ids) == 1}
    if not picked or not state.get("_user_id"):
        return ""
    try:
        names, text = await run_off_loop(partial(_remember, str(state["_user_id"]), picked))
    except Exception:
        logger.exception("[GRAPH:v2] the models named were not saved")
        return ""
    if not names:
        return ""
    _in_state(state, {kind: picked[kind] for kind in names}, text)
    logger.info("[GRAPH:v2] default models saved: %s", sorted(names))
    return await localize_reply(state, line_of(names))


def _in_state(state: Any, changed: dict[str, Optional[str]], text: Optional[dict]) -> None:
    """The turn's copy of the preferences, and the chat's text model from its next turn on."""
    prefs = state.get("_agent_preferences")
    prefs = dict(prefs) if isinstance(prefs, dict) else {}
    after = {**model_choice.stored(prefs), **changed}
    state["_agent_preferences"] = {**prefs, model_choice.KEY: {kind: model for kind, model in after.items() if model}}
    if text is not None:
        state[MODEL_NEXT_KEY] = text


def model_of(kind: str, name: str) -> Optional[str]:
    """The id of the model ``name`` is for ``kind``, as an action names it; None for none of them."""
    from app.agents.graph.agent_v2.named_settings import image_model, image_model_ids, text_model
    from app.agents.graph.agent_v2.video_adapters import model_id

    if kind == TEXT:
        return text_model(name)
    if kind == IMAGE:
        key = image_model(name)
        return image_model_ids().get(key) if key else None
    return model_id(name) or None


def names_of(kind: str) -> list[str]:
    from app.agents.graph.agent_v2.named_settings import image_models, text_models
    from app.agents.graph.agent_v2.video_adapters import model_names

    if kind == TEXT:
        return list(text_models().values())
    return [m.label for m in image_models().values()] if kind == IMAGE else list(model_names())


def check_default_model(n: int, action: ManageAction) -> list[dict]:
    """``set_default_model`` names a kind and a model of it, or "default"."""
    from app.agents.graph.agent_v2.validate import error
    from app.mcp.model_defaults import RESET

    name = action.model.strip()
    if not action.model_kind or not name:
        return [error(n, "model", "needs_model")]
    if name.casefold() != RESET and model_of(action.model_kind, name) is None:
        return [error(n, "model", "unknown_default_model", available=names_of(action.model_kind))]
    return []


async def run_default_model(ctx: Any, action: ManageAction) -> AsyncIterator[ActionResult]:
    """``set_default_models``' body for the kind and model the action names."""
    from app.agents.graph.reply_language import localize_reply
    from app.agents.tools.account_data import AccountDataError, chat_caller, run_op
    from app.mcp.model_defaults import RESET

    state, kind = ctx.state, action.model_kind
    reset = action.model.strip().casefold() == RESET
    model = None if reset else model_of(kind, action.model.strip())
    try:
        body = await run_op("set_default_models", chat_caller(state), **{kind: RESET if reset else model or action.model})
    except AccountDataError as exc:
        yield ActionResult(ok=False, noop=True, text=await localize_reply(state, exc.message), code=exc.code)
        return
    now = body["default_models"][kind]
    _in_state(state, {kind: None if reset else now["id"]},
              {"slug": now["id"], "name": now["name"], "picked": bool(now["chosen"])} if kind == TEXT else None)
    text = (f"Back to Postory's own choice: {_WORDS[kind].format(now['name'])}." if reset else line_of({kind: now["name"]}))
    yield ActionResult(ok=True, noop=True, text=await localize_reply(state, text))


__all__ = ["check_default_model", "keep", "line_of", "named", "run_default_model"]
