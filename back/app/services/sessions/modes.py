"""Chat mode, surface and model resolution for a session's ``state``.

Moved out of ``app/api/routes/sessions.py``; that route re-exports every name.
Refusals raise :class:`~app.services.sessions.errors.ModeNotAllowed`, which the
routes map to their 403.
"""

import logging
from typing import Optional

from app.agents.slug_compat import normalize_model_slug
from app.models.reference import AIModel
from app.models.user import User
from app.schemas.session import ModelOption
from app.services.llm import direct_routes, local_ai
from app.services.llm.chat_default import SYSTEM_SLUGS, default_chat_model_slug
from app.services.sessions.errors import ModeNotAllowed

# Pinned to the route's name: this code logged as the route before the move.
logger = logging.getLogger("app.api.routes.sessions")

#: The retired Account Assistant's mode row (that product left Postory).
ASSISTANT_MODE_SLUG = "assistant"


def _resolve_mode_state(db, mode, user: User) -> Optional[dict[str, str]]:
    """Session `mode` state for a client-picked mode, canonicalised against `modes`.

    Both halves of the stored block used to come straight off the request body,
    and only the SLUG was ever authorized — while `state_helpers` resolved the
    mode by slug *or* name, so a crafted `name` could reach a domain the slug was
    not allowed into.

    The name is now read from the row, never from the client, so the two can no
    longer disagree; authorization is the row's own `admin_only` flag. An
    unrecognised slug resolves to None (= default auto), which is what it already
    behaved as.
    """
    if not mode or not mode.slug:
        return None
    from app.models.reference import Mode

    row = db.query(Mode).filter(Mode.slug == mode.slug).first()
    if row is None:
        logger.warning("[ROUTE] Unknown chat mode slug %r — falling back to auto", mode.slug)
        return None
    if row.admin_only and not user.is_admin:
        raise ModeNotAllowed()
    return {"slug": row.slug, "name": row.name}


def _resolve_surface_and_mode(db, data, user: User) -> tuple[str, Optional[dict[str, str]]]:
    """The new session's `surface` and `mode` state.

    Only the Post Studio surface is creatable: the Account Assistant left
    Postory. Its `assistant` mode row may still be sent by an older client, so a
    mode of `assistant` resolves to None (default auto) instead of a chat no graph
    domain serves.
    """
    mode_state = _resolve_mode_state(db, data.mode, user) if data.mode else None
    if mode_state and mode_state.get("slug") == ASSISTANT_MODE_SLUG:
        logger.info("[ROUTE] retired assistant mode requested — falling back to auto")
        mode_state = None
    return "posts", mode_state


def ensure_session_mode_allowed(db, state: dict, user: User) -> None:
    """Enforce admin-only modes on every turn, not just creation.

    The mode is fixed on the session, but a mode can be flagged admin_only after
    chats already exist. Read the flag from the row — never from the
    client-supplied state block. Raises :class:`ModeNotAllowed`.
    """
    session_mode = state.get("mode")
    session_mode_slug = session_mode.get("slug") if isinstance(session_mode, dict) else None
    if session_mode_slug:
        from app.models.reference import Mode
        mode_row = db.query(Mode).filter(Mode.slug == session_mode_slug).first()
        if mode_row is not None and mode_row.admin_only and not user.is_admin:
            raise ModeNotAllowed()


def _enabled_model_rows(db) -> list[tuple[str, str]]:
    """``(slug, provider)`` of the rows the product currently offers, in dropdown order.

    The same rows as `model_config.get_active_model_slugs()` — the canonical
    registry read — but through the ORM. `model_config` cannot be imported from a
    route: it drags litellm + ADK (~7 s) into the web process, and these handlers
    are `async`, so the import would stall the event loop. Same reason
    `agent_runner` is imported inside its one handler.
    """
    rows = (
        db.query(AIModel.slug, AIModel.provider)
        .filter(
            AIModel.is_disabled.is_(False),
            AIModel.provider.isnot(None),
            AIModel.api_name.isnot(None),
        )
        .order_by(AIModel.order)
        .all()
    )
    # A local run on a subscription offers its rows after the DB's (services/llm/local_ai; none off it).
    return [(row[0], row[1]) for row in rows] + [(r["slug"], r["provider"]) for r in local_ai.virtual_rows()]


def _enabled_model_slugs(db) -> list[str]:
    """Slugs the product currently offers, in dropdown order."""
    return [slug for slug, _ in _enabled_model_rows(db)]


def _resolve_model_state(db, model: Optional[ModelOption]) -> Optional[dict]:
    """Session `models` state for the client's model, pinned to an enabled slug.

    ``picked`` keeps whether the user chose it in a picker (``ModelOption.picked``)
    (a route before OpenRouter may treat the two apart: `direct_routes.claude_model`). A slug coerced to the default is the system's choice.

    The slug arrives straight from the request body and `model_config._get_config`
    happily runs any row of `ai_models` — including one switched off
    (`is_disabled`, e.g. the pricier Opus tier). Anything not enabled is coerced to
    the chat default rather than rejected: the FE only offers enabled models,
    but a stale localStorage/session pick of a since-disabled model is real client
    state, and `_get_config` already treats an unknown slug as "use the default".
    Fails open on an empty catalogue (DB hiccup) so a registry read error can't
    block every chat.

    The default follows whether Claude can serve (`direct_routes.claude_available`),
    on every turn: a model no user picked is the system's, so an unpicked
    Claude row while Claude cannot serve, and an unpicked system row (`chat_default.SYSTEM_SLUGS`)
    whenever it is not the current default, become the current default.
    A picked model stays as picked.
    """
    if model is None:
        return None

    slug = normalize_model_slug(model.slug) or model.slug
    local_ai.validate_model(slug)
    rows = _enabled_model_rows(db)
    enabled = [s for s, _ in rows]
    if not enabled:
        return {"slug": slug, "name": model.name, "picked": model.picked}
    if slug in enabled:
        if model.picked:
            return {"slug": slug, "name": model.name, "picked": True}
        provider = dict(rows)[slug]
        available = direct_routes.claude_available()
        follows_default = (provider == direct_routes.CLAUDE_PROVIDER and not available) or (
            slug in SYSTEM_SLUGS
        )
        if not follows_default:
            return {"slug": slug, "name": model.name, "picked": False}
        default = default_chat_model_slug(enabled, available=available)
        if default is None or default == slug:
            return {"slug": slug, "name": model.name, "picked": False}
        logger.info("[ROUTE] Unpicked model '%s' follows the chat default '%s'", slug, default)
        return _default_state(db, default)

    default = default_chat_model_slug(enabled)
    logger.warning(f"[ROUTE] Model slug '{model.slug}' is not enabled — falling back to '{default}'")
    return _default_state(db, default)


def turn_model_state(db, current) -> Optional[dict]:
    """The session's ``models`` for a turn sent with no model of its own (the API, an AI app, a feed), when it
    changes: a chat with none, or one the system chose, takes today's default, so its gate, its agents and its
    bill read one model. None: it stays (a pick, or already the default)."""
    current = current if isinstance(current, dict) and current.get("slug") else None
    if current and current.get("picked"):
        return None
    if current:
        fresh = _resolve_model_state(db, ModelOption(
            slug=current["slug"], name=current.get("name") or current["slug"], picked=False))
        return fresh if fresh and fresh["slug"] != current["slug"] else None
    default = default_chat_model_slug(_enabled_model_slugs(db))
    return _default_state(db, default) if default else None


def _default_state(db, slug: str) -> dict:
    name = local_ai.name_of(slug) or db.query(AIModel.name).filter(AIModel.slug == slug).scalar() or slug
    return {"slug": slug, "name": name, "picked": False}
