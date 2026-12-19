"""The settings one chat v2 action runs with because the user's message names them: the writer
model, the post type and the image model, resolution and shape — over the chat's own, for that action alone.

One ephemeral state key, set by the action's adapter (``agent_v2/named_settings``) and cleared as the next action
starts, when the batch ends, at a v2 turn's entry and by a rescued turn. The chat's ``models`` and ``post_type`` are
never swapped: they persist, and a Stop would leave them swapped. A leaf module: ``slug_compat``,
``services/post_formats`` and the image cards read it.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

ACTION_SETTINGS_KEY = "_v2_action_settings"
#: ``{zone}``: the zone the running action's time was said in (``agent_v2/named_zone``), its time told there too.
NAMED_ZONE_KEY = "_v2_named_zone"
#: ``post_type`` of an action whose words ask for no post type.
NO_POST_TYPE = "none"


def _settings(state: Any) -> Mapping:
    value = state.get(ACTION_SETTINGS_KEY) if state is not None else None
    return value if isinstance(value, Mapping) else {}


def set_action_settings(state: Any, *, model: Optional[str] = None, post_type: Optional[str] = None,
                        image: Optional[Mapping] = None) -> None:
    """The running action's named settings; with none of them, the key is cleared."""
    named = {k: v for k, v in (("model", model), ("post_type", post_type), ("image", dict(image or {}))) if v}
    state[ACTION_SETTINGS_KEY] = named or None
    _rebind(state)


def clear_action_settings(state: Any) -> None:
    state[ACTION_SETTINGS_KEY] = None
    if state.get(NAMED_ZONE_KEY) is not None:
        state[NAMED_ZONE_KEY] = None
    _rebind(state)


def _rebind(state: Any) -> None:
    """The turn's engine on a local subscription follows the model now in force (a no-op off it)."""
    from app.services.llm import local_ai

    local_ai.rebind_action(state)


def set_named_zone(state: Any, zone: str) -> None:
    """The zone the running action's time was said in (an IANA name or an offset)."""
    state[NAMED_ZONE_KEY] = {"zone": zone.strip()} if zone.strip() else None


def named_zone(state: Any) -> dict:
    value = state.get(NAMED_ZONE_KEY) if state is not None else None
    return dict(value) if isinstance(value, Mapping) and value.get("zone") else {}


def action_model_slug(state: Any) -> Optional[str]:
    """The writer model the message names for the running action (an enabled row's slug), else None."""
    return _settings(state).get("model") or None


def action_post_type(state: Any) -> Optional[str]:
    """The post type named for the running action: a card's slug, :data:`NO_POST_TYPE`, or None (none named)."""
    return _settings(state).get("post_type") or None


def action_image(state: Any) -> dict:
    """``{model, resolution, aspect}`` named for the running action's image, each only when named."""
    image = _settings(state).get("image")
    return dict(image) if isinstance(image, Mapping) else {}


__all__ = ["ACTION_SETTINGS_KEY", "NO_POST_TYPE", "action_image", "action_model_slug", "action_post_type",
           "NAMED_ZONE_KEY", "clear_action_settings", "named_zone", "set_action_settings", "set_named_zone"]
