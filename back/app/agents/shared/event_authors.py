"""Stable event-author metadata shared by live agents and transcript readers.

Keep this leaf free of agent implementations, SDKs, model configuration and DB
access: reading a saved chat must not load the graph that originally wrote it.
"""

ASSISTANT_AGENT_NAME = "health_assistant"
INTENT_ROUTER_NAME = "intent_router"
POST_PLANNER_NAME = "post_planner"
EDIT_PLANNER_NAME = "edit_planner"
THREAD_PLANNER_NAME = "thread_planner"
THREAD_RENUMBER_NAME = "thread_renumberer"
MANAGE_PLANNER_NAME = "manage_planner"
SCHEDULE_PLANNER_NAME = "schedule_planner"
IMAGE_PLANNER_NAME = "image_planner"

# Function-node final replies carry their workflow's name and remain visible.
# Only model plumbing and dynamically named writers are progress-only authors.
_INTERNAL_AUTHORS = {
    INTENT_ROUTER_NAME,
    POST_PLANNER_NAME,
    EDIT_PLANNER_NAME,
    THREAD_PLANNER_NAME,
    THREAD_RENUMBER_NAME,
    MANAGE_PLANNER_NAME,
    SCHEDULE_PLANNER_NAME,
    IMAGE_PLANNER_NAME,
}
_INTERNAL_AUTHOR_PREFIXES = ("writer_",)


def is_internal_graph_author(author: str | None) -> bool:
    """True when an event author is internal graph plumbing (never user-facing)."""
    if not author:
        return False
    if author in _INTERNAL_AUTHORS:
        return True
    return author.startswith(_INTERNAL_AUTHOR_PREFIXES)
