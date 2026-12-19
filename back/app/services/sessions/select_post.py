"""Select a post on a chat's board (``POST /sessions/{id}/select-post``).

Split out of ``services/sessions/chat.py`` (its line cap). It
writes through ``chat.update_session_state`` at call time (``_chat.<name>``), so
tests that patch it on that module still reach this path.
"""

from app.services.adk_session import get_session
from app.services.sessions import chat as _chat
from app.services.sessions.errors import PostNotSelectable
from app.services.sessions.state import get_posts_from_state


async def select_post(user_id, session_id: str, post_ids, *, edit_lease_token: str | None = None):
    """Set the posts selected on the board so the agent knows which ones to focus on; the updated session or None.

    ``post_ids``: the whole selection ([] none; one id, or a bare id or None from a tab opened before).
    Each names a live post on the board: an archived or unknown id raises:
    class:`PostNotSelectable` and writes nothing (the composer showed "Post 0" for it).
    One post is ``selected_post_id``, several ``selected_post_ids`` (``agents/shared/selection``). Read under
    the caller's edit lease, so an archive cannot land between this check and the write.
    """
    from app.agents.shared.selection import selection_delta

    if post_ids is None or isinstance(post_ids, str):
        post_ids = [post_ids] if post_ids else []
    ids = list(dict.fromkeys(str(i) for i in post_ids if i))
    if ids:
        await _require_live_posts(user_id, session_id, ids)
    return await _chat.update_session_state(
        user_id=user_id,
        session_id=session_id,
        state_delta=selection_delta(ids),
        edit_lease_token=edit_lease_token,
    )


async def _require_live_posts(user_id, session_id: str, post_ids: list[str]) -> None:
    """Raise :class:`PostNotSelectable` unless every id is a live post on the board."""
    session = await get_session(user_id, session_id, with_events=False)
    live, _archived, _selected = get_posts_from_state(
        (session.state or {}) if session else {}, session_id=session_id,
    )
    on_board = {p.id for p in live}
    if any(pid not in on_board for pid in post_ids):
        raise PostNotSelectable()
