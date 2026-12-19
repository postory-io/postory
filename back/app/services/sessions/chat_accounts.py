"""The route's side of the chat's default accounts ("Write for"): ``PUT /accounts``.

``set_accounts`` runs ``account_set.set_default`` on a copy of the session state (off the loop) — the board pinned
first, then the chat's keys — and writes both in one state write. No post moves, so there is nothing to undo.
"""

from __future__ import annotations

import logging
from copy import deepcopy
from typing import Any, Optional

from app.models.user import User
from app.schemas.session import SetChatAccountsRequest

logger = logging.getLogger(__name__)


class AccountsRefused(Exception):
    """A default change that cannot run: ``code`` for the client."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


async def set_accounts(db, user: User, session_id: str, session, data: SetChatAccountsRequest, *,
                       edit_lease_token: Optional[str] = None) -> Any:
    """The updated session; raises :class:`AccountsRefused`."""
    from app.services.adk_session import update_session_state
    from app.services.loop_safe_locks import run_off_loop
    from app.services.sessions.account_set import CHAT_KEYS, SetRefused, set_default

    start = dict(session.state or {})
    work = deepcopy(start)
    work["_user_id"] = str(user.id)
    provided = data.model_fields_set
    kwargs: dict[str, Any] = {"ids": data.social_connection_ids} if "social_connection_ids" in provided and \
        data.social_connection_ids is not None else {"add": data.add or [], "remove": data.remove or []}
    try:
        await run_off_loop(lambda: set_default(db, user, work, **kwargs))
    except SetRefused as exc:
        raise AccountsRefused(exc.code) from exc
    delta: dict[str, Any] = {key: work.get(key) for key in (*CHAT_KEYS, "posts", "archived_posts")
                             if work.get(key) != start.get(key)}
    if not delta:
        return session
    return await update_session_state(user_id=user.id, session_id=session_id, state_delta=delta,
                                      edit_lease_token=edit_lease_token)


__all__ = ["AccountsRefused", "set_accounts"]
