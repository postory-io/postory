"""Who says yes to a paid make (an image, a video, a voice, a rebuilt writing profile): the approval half of a quote.

The user's own ask is the yes wherever it already covers the make (a
scheduled task with nobody watching stopped at a price nobody was there to accept). The price is always stated; a
person in the chat who has not agreed to it still answers first. An API key has nobody to ask.
"""

from __future__ import annotations

from app.mcp import confirm_store

#: A quote's ``approval_status`` in an AI app: a yes to the price, or an ask that already covers it.
YES_OR_PRIOR_ASK = "yes_or_prior_ask"

_COVERED = (
    "after their yes, or at once when their ask already covers it: they said to make it without asking, named a "
    "budget the price fits, or this runs as a scheduled task or automation they set up; then say the price with the result"
)


def approval(caller, *, show: str, tool: str, hint_id: str, more: str = "") -> dict:
    """``approval_status``, ``note`` and ``hint_id`` (its words over REST) of a quote. ``show``: what the user is told first."""
    if confirm_store.by_api_key(caller):
        return {
            "approval_status": confirm_store.NOT_REQUIRED,
            "note": f"API key: no yes to wait for. Call {tool} with only this confirmation_token to start it.{more}",
            "hint_id": hint_id,
        }
    return {
        "approval_status": YES_OR_PRIOR_ASK,
        "note": f"Show the user {show}; call {tool} with only this confirmation_token {_COVERED}.{more}",
        "hint_id": hint_id,
    }


__all__ = ["YES_OR_PRIOR_ASK", "approval"]
