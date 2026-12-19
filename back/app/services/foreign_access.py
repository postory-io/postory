"""Whether a user reaches past their own account: never. Each user opens, reads and changes only their own chats,
channels and data, and every account they connect is theirs alone."""

from typing import Any, Optional


def reaches_others(user: Any) -> bool:
    """Whether ``user`` may open another user's chats, channels and data: no one may."""
    return False


async def others_chat(user: Any, session_id: str) -> Optional[dict[str, Any]]:
    """Another user's chat ``user`` may read (``user_id``, ``user_name``, ``user_avatar_url``): none."""
    return None
