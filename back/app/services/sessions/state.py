"""Pure readers over a chat session's ``state`` blob.

Moved out of ``app/api/routes/sessions.py`` so ``posts_session`` and the route itself read session state from a service, not from another route.
``routes/sessions.py`` re-exports every name here.

The three ``get_in_progress_*`` readers are looked up on THIS module at call time,
so a test that fakes them patches ``app.services.sessions.state``.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.agents.shared.constants import MODEL_BEFORE_ONE_OFF_KEY
from app.agents.slug_compat import normalize_model_slug
from app.agents.tools.in_progress import (
    get_in_progress_archived_ids,
    get_in_progress_posts,
    get_in_progress_updates,
)
from app.agents.tools.post_order import place_pending_posts
from app.schemas.session import DropdownOption, ModelOption, SessionPost
from app.services.post_formats import STATE_KEYS, stored_format
from app.services.sessions.post_updates import thread_parts

# The keys older chats kept their post format under (post_type -> post_format -> size): a cleared
# post_type clears them too, else ``stored_format`` would read the old one back.
_STATE_KEY_ALIASES: dict[str, list[str]] = {
    "post_type": list(STATE_KEYS[1:]),
}


def get_dropdown_from_state(state: dict, key: str) -> DropdownOption | None:
    """Extract a dropdown option from session state.

    Args:
        state: The session state dict.
        key: The key to extract (e.g., "mode", "post_type").

    Returns:
        DropdownOption or None.
    """
    if key == "post_type":
        # Its card, whatever the state stored: a removed format reads as none.
        card = stored_format(state)
        return DropdownOption(**card.option()) if card else None
    data = state.get(key)
    if data and isinstance(data, dict) and "slug" in data:
        return DropdownOption(slug=data["slug"], name=data["name"], description=data.get("description"))
    return None


def get_model_option_from_state(state: dict) -> ModelOption | None:
    """The session's chat model (``state["models"]``) with whether a user picked it.

    A stored model without ``picked`` (every session before the flag) reads as the
    system's choice.
    """
    # A turn running on a one-off model ("Recreate with Grok"): the chat's own.
    data = state.get(MODEL_BEFORE_ONE_OFF_KEY) or state.get("models")
    if data and isinstance(data, dict) and "slug" in data:
        return ModelOption(
            slug=data["slug"], name=data["name"], description=data.get("description"),
            picked=data.get("picked") is True,
        )
    return None


def get_dropdown_list_from_state(state: dict, key: str) -> list[DropdownOption] | None:
    """Extract a list of dropdown options from session state.

    Handles backward compatibility: if the stored value is a single dict
    (old sessions), it wraps it in a list automatically.

    Args:
        state: The session state dict.
        key: The key to extract (e.g., "models", "language").

    Returns:
        List of DropdownOption or None.
    """
    data = state.get(key)
    # Backward compat: if value is a single dict (old format), wrap in list
    if data and isinstance(data, dict) and "slug" in data and "name" in data:
        return [DropdownOption(slug=data["slug"], name=data["name"], description=data.get("description"))]
    if data and isinstance(data, list):
        result = []
        for item in data:
            if isinstance(item, dict) and "slug" in item and "name" in item:
                result.append(DropdownOption(slug=item["slug"], name=item["name"], description=item.get("description")))
        return result if result else None
    return None


def _as_datetime(value: object) -> datetime | None:
    """Coerce a session-state timestamp (ISO string or datetime) to an aware datetime.

    Session state round-trips through JSON, so timestamps arrive as strings; the
    in-memory progress store holds whatever the tool wrote. Returns None when the
    value is absent or unparseable so callers can fall back.
    """
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
    return None


def _parse_post(p: dict) -> SessionPost | None:
    """Parse a post dict into a SessionPost schema object.

    Args:
        p: The post dict from session state.

    Returns:
        SessionPost object or None if invalid.
    """
    try:
        created_at = p.get("created_at")
        updated_at = p.get("updated_at")
        archived_at = p.get("archived_at")
        # Handle both ISO string and datetime objects
        if isinstance(created_at, str):
            created_at = datetime.fromisoformat(created_at)
        if isinstance(created_at, datetime) and created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        if isinstance(updated_at, str):
            updated_at = datetime.fromisoformat(updated_at)
        if isinstance(updated_at, datetime) and updated_at.tzinfo is None:
            updated_at = updated_at.replace(tzinfo=timezone.utc)
        if isinstance(archived_at, str):
            archived_at = datetime.fromisoformat(archived_at)
        if isinstance(archived_at, datetime) and archived_at.tzinfo is None:
            archived_at = archived_at.replace(tzinfo=timezone.utc)

        parts = thread_parts(p.get("parts"))
        return SessionPost(
            id=p["id"],
            post=p.get("post", ""),
            parts=parts,
            part_delays=p.get("part_delays"),
            is_thread=bool(p.get("is_thread")) or parts is not None,
            created_at=created_at or datetime.now(timezone.utc),
            updated_at=updated_at or datetime.now(timezone.utc),
            archived_at=archived_at,
            parent_id=p.get("parent_id"),
            model=normalize_model_slug(p.get("model")),
            content_platform=p.get("content_platform"),
            db_post_id=p.get("db_post_id"),
            saved_draft_id=p.get("saved_draft_id"),
            topic_tag=p.get("topic_tag"),
            community_id=p.get("community_id"),
            share_with_followers=bool(p.get("share_with_followers", True)),
            is_ghost=bool(p.get("is_ghost", False)),
            social_connection_id=p.get("social_connection_id"),
            accounts_cleared=bool(p.get("accounts_cleared")),
            per_connection_settings=dict(p.get("per_connection_settings") or {}),
            media_rev=int(p.get("media_rev") or 0),
        )
    except (KeyError, TypeError, ValueError):
        return None


def get_posts_from_state(state: dict, session_id: str | None = None) -> tuple[list[SessionPost], list[SessionPost], str | None]:
    """Extract active posts, archived posts, and selected_post_id from session state.

    Args:
        state: The session state dict.
        session_id: Optional session ID to also check the in-memory progress store
            (for posts created during an active agent run that aren't in the DB yet).

    Returns:
        Tuple of (active_posts list, archived_posts list, selected_post_id).
    """
    active_posts: list[SessionPost] = []
    archived_posts: list[SessionPost] = []
    selected_post_id: str | None = state.get("selected_post_id")

    # Get IDs of posts archived during an active agent run (not yet in DB).
    archived_during_run = get_in_progress_archived_ids(session_id) if session_id else set()

    for p in state.get("posts", []):
        post = _parse_post(p)
        if post and post.id not in archived_during_run:
            active_posts.append(post)

    # Also collect pending posts not yet merged (visible during agent run)
    merged_ids = {p.id for p in active_posts}
    pending_raw: list[dict] = []
    for key, value in state.items():
        if key.startswith("_pending_post:") and isinstance(value, dict):
            post = _parse_post(value)
            if post and post.id not in merged_ids:
                pending_raw.append(value)
                merged_ids.add(post.id)

    # Check in-memory progress store for posts created during an active agent run.
    # ADK doesn't persist tool_context.state to the DB until the run finishes,
    # so this lets the polling endpoint show posts progressively.
    if session_id:
        for p in get_in_progress_posts(session_id):
            post = _parse_post(p)
            if post and post.id not in merged_ids:
                pending_raw.append(p)
                merged_ids.add(post.id)

    # A replacement shows in its replaced card's slot while the run is live too.
    active_posts = [
        post
        for item in place_pending_posts(active_posts, pending_raw, id_of=lambda post: post.id)
        if (post := item if isinstance(item, SessionPost) else _parse_post(item)) is not None
    ]

    if session_id:
        # Apply in-progress updates: replace content for posts being updated
        # by parallel updater sub-agents (same visibility issue as creates).
        updates_by_id = {u["post_id"]: u for u in get_in_progress_updates(session_id)}
        if updates_by_id:
            for i, post in enumerate(active_posts):
                upd = updates_by_id.get(post.id)
                if upd:
                    # model_copy does NOT validate: an ISO string from the store would
                    # sit in a datetime field and reach the client unconverted.
                    changes = {
                        "post": upd["content"],
                        "updated_at": _as_datetime(upd.get("updated_at")) or post.updated_at,
                    }
                    if "parts" in upd:
                        changes["parts"] = thread_parts(upd["parts"])
                        changes["is_thread"] = changes["parts"] is not None
                    active_posts[i] = post.model_copy(update=changes)

    for p in state.get("archived_posts", []):
        post = _parse_post(p)
        if post:
            archived_posts.append(post)

    # Sort archived posts by archived_at descending (most recent first)
    archived_posts.sort(key=lambda p: p.archived_at or p.updated_at, reverse=True)

    return active_posts, archived_posts, selected_post_id
