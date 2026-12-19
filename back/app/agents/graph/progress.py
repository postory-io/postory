"""Progress-marker events: live tool chips from inside function nodes.

FunctionNode events are authored by the workflow name ("postory_root"), so a
plain message yield would surface as a chat bubble. Instead long-running steps
yield a sentinel text — ``[progress:<tool_name>]`` — which run_agent and the
sessions API map to a tool_call chip (the FE already has labels and rich
bubbles for names like ``web_search`` / ``extract_link_content``) and never
treat as content or the final response.
"""

import re
from typing import Optional

from google.adk.events import Event

_PROGRESS_RE = re.compile(r"^\[progress:([a-z0-9_]+)\]$")


def progress_event(tool_name: str) -> Event:
    """An event that renders as a '<tool> running...' chip, not a message."""
    return Event(message=f"[progress:{tool_name}]")


def parse_progress_marker(text: str) -> Optional[str]:
    """The tool name when ``text`` is a progress marker, else None."""
    if not text:
        return None
    m = _PROGRESS_RE.match(text.strip())
    return m.group(1) if m else None
