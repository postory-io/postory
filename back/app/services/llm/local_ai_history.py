"""Historical billing merge, available when the optional adapter is absent."""
from typing import Any


def final_history(state: Any, user_id: str, session_id: str) -> dict:
    from app.services.llm import local_ai
    from app.services.turn_subscription import history
    active = local_ai.current_history(state, str(user_id), session_id)
    return active if active is not None else history(state, user_id=str(user_id), session_id=session_id)


def billing_delta(state: Any, user_id: str, session_id: str) -> dict:
    from app.services.llm import local_ai
    from app.services.turn_subscription import BILLING_KEY
    task = (state.get("_turn") or {}).get("task_id") if state is not None else None
    saved = state.get(BILLING_KEY) if state is not None else None
    historical = isinstance(saved, dict) and task and saved.get("task_id") == task
    active = local_ai.current_history(state, str(user_id), session_id)
    if active is None and not historical:
        return {}
    return {BILLING_KEY: active if active is not None else final_history(state, user_id, session_id)}
