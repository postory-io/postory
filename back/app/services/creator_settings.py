from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.user import User
from app.services.llm.local_ai_access import may_opt_in


def get_agent_preferences(db: Session, user: User) -> dict:
    """Get the user's agent preferences, returning defaults if not set."""
    default = {
        "assistant_preferences": {"content": "", "enabled": True},
        "writer_preferences": {"content": "", "enabled": True},
    }
    if user.agent_preferences is None:
        return default

    # Merge with defaults so new sections always appear
    prefs = user.agent_preferences
    for key in default:
        if key not in prefs:
            prefs[key] = default[key]
    return prefs


def update_agent_preferences(db: Session, user: User, preferences: dict) -> dict:
    """Update the user's agent preferences."""
    db.refresh(user, with_for_update=True)
    if any((preferences.get("local_subscriptions") or {}).values()) and not may_opt_in(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="These subscriptions belong to the owner of this installation.",
        )
    merged = dict(user.agent_preferences or {})
    merged.pop("writer_preferences_list", None)
    for key, value in preferences.items():
        merged[key] = {**(merged.get(key) or {}), **value} if isinstance(value, dict) else value
    user.agent_preferences = merged
    db.commit()
    db.refresh(user)
    return user.agent_preferences


def set_section(db: Session, user: User, key: str, section: dict) -> dict:
    """One section of the user's agent preferences (``assistant_preferences`` or
    ``writer_preferences``) set to ``section`` (``{content, enabled}``), the others kept:
    :func:`update_agent_preferences` replaces the whole dict, so a chat's "remember …"
    merges here. Validated as the settings page's save is
    (``AgentPreferencesUpdate``: the instructions cap); raises its ValidationError."""
    from app.schemas.creator_settings import AgentPreferencesUpdate

    checked = AgentPreferencesUpdate.model_validate({key: section}).model_dump(exclude_unset=True)
    return update_agent_preferences(db, user, {key: checked[key]})
