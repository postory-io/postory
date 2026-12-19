"""Chat-session readers: session ``state`` parsing and ADK events → messages.

Facade over ``state`` (pure readers of the ``sessions.state`` blob) and
``messages`` (event parsing plus the per-process parse cache). Routes import from
here; ``app/api/routes/sessions.py`` re-exports the same names for older callers.

``_messages_cache`` here IS ``messages._messages_cache`` — the same dict object.
Patch a function where it is read (``state`` / ``messages``), never here.
"""

from .messages import (
    _MESSAGES_CACHE_MAX,
    _messages_cache,
    _parse_events_to_messages,
    events_to_messages,
    invalidate_messages_cache,
    parse_post,
)
from .state import (
    _STATE_KEY_ALIASES,
    _as_datetime,
    _parse_post,
    get_dropdown_from_state,
    get_model_option_from_state,
    get_dropdown_list_from_state,
    get_posts_from_state,
)

__all__ = [
    "_MESSAGES_CACHE_MAX",
    "_STATE_KEY_ALIASES",
    "_as_datetime",
    "_messages_cache",
    "_parse_events_to_messages",
    "_parse_post",
    "events_to_messages",
    "get_dropdown_from_state",
    "get_model_option_from_state",
    "get_dropdown_list_from_state",
    "get_posts_from_state",
    "invalidate_messages_cache",
    "parse_post",
]
