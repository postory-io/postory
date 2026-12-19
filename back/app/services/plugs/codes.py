"""Why an Auto-plug run or action did not go as planned — codes, never prose.

``post_plug_runs.error_code`` holds one of these; ``REASON_TEXT`` is the one
English sentence for each (the bell notification, the run summary's
``reason``); the web app words them per locale from the code.

A leaf module: the network calls (``x_api``, ``bluesky_api``, ``threads_api``)
and the providers' ``repost`` raise these exceptions, so it imports nothing of ours.
"""

from __future__ import annotations

#: The account's grant is dead or lacks a permission: a reconnect fixes it.
AUTH = "auth"
#: Part 1 is gone from the network (deleted there, 404).
POST_GONE = "post_gone"
#: The user deleted the post from the network through Postory.
DELETED = "deleted"
#: The plug was removed from the post before it fired.
PLUG_REMOVED = "plug_removed"
#: The AI app or API key that set the plug may no longer publish (revoked, its
#: publish scope gone, AI publishing off): the action was not sent.
APP_DENIED = "app_access_denied"
#: AI access (the account's or that app's) was paused when the action was due.
APP_PAUSED = "app_access_paused"
#: The account has no plan, or its trial's posts on X are used up.
NO_PLAN = "no_plan"
#: The account's network no longer takes the plug's actions.
UNSUPPORTED = "unsupported"
#: The network's rate limit, still hit after the last attempt.
RATE_LIMITED = "rate_limited"
#: The network refused the action (a 4xx: duplicate, restricted, too long…).
REFUSED = "refused"
#: The network failed the action (a 5xx or an unreadable answer).
PLATFORM_ERROR = "platform_error"
#: The action was handed to the network but its answer never came back: it
#: may be live, so it is never sent again.
UNCONFIRMED = "unconfirmed"

REASON_TEXT: dict[str, str] = {
    AUTH: "The channel needs reconnecting.",
    POST_GONE: "The post is no longer on the network.",
    DELETED: "The post was deleted from the network.",
    PLUG_REMOVED: "The Auto-plug was removed.",
    APP_DENIED: "The app or API key that set it can no longer publish.",
    APP_PAUSED: "AI access was paused when it was due.",
    NO_PLAN: "Your plan has no posts left for it.",
    UNSUPPORTED: "The network no longer allows it.",
    RATE_LIMITED: "The network's rate limit was reached.",
    REFUSED: "The network refused it.",
    PLATFORM_ERROR: "The network didn't answer.",
    UNCONFIRMED: "Couldn't confirm it went out — check the post.",
}

#: A like read's outcomes besides a count.
READ_TRANSIENT = "transient"
READ_AUTH = AUTH
READ_GONE = POST_GONE


class ActionFailed(Exception):
    """A reply or repost that did not go out (or may have, ``UNCONFIRMED``).

    ``retryable`` is True only when the request certainly created nothing: an
    explicit 429, or a connection error before the request was sent.
    """

    def __init__(self, code: str, detail: str = "", *, retryable: bool = False) -> None:
        self.code = code
        self.detail = detail
        self.retryable = retryable
        super().__init__(detail or code)


class ReadFailed(Exception):
    """A like read that gave no count: ``READ_TRANSIENT``, ``READ_AUTH`` or ``READ_GONE``."""

    def __init__(self, outcome: str, detail: str = "") -> None:
        self.outcome = outcome
        self.detail = detail
        super().__init__(detail or outcome)


def reason(code: str | None) -> str | None:
    """The English sentence for ``code`` (None for none or an unknown one)."""
    return REASON_TEXT.get(code or "")
