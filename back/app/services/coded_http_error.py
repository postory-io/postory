"""An HTTP refusal that names its case with a stable machine code.

The body is ``{"detail": "<the server's sentence>", "code": "<snake_case>", ...fields}``:
``detail`` stays the same plain string every client already reads (MCP, the
publisher's ``str(exc)``, the web app in English), and ``code`` plus any named
fields (a handle) is what a client branches on or translates by — never the
words of ``detail``. The handler is ``main.coded_http_exception_handler``.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

from fastapi import HTTPException

#: The account's token is gone; fields: ``handle``, ``platform``.
RECONNECT_REQUIRED = "reconnect_required"
#: Something already claims this (post, account) delivery.
DELIVERY_CLAIMED = "delivery_claimed"
#: The row is the record of thread parts that are already live.
THREAD_PART_LIVE = "thread_part_live"
#: A caller's ``expect_status`` no longer holds: the post changed meanwhile
#: (a stale calendar draft scheduled from another tab); fields: ``status``.
POST_STATUS_CHANGED = "post_status_changed"
#: A ``generate_post`` run met a post that neither it nor its ``reply_to`` chain made.
POST_NOT_IN_GENERATION = "post_not_in_generation"
#: A caller's read of a delivery (``expect_status``, ``expect_scheduled_at``) no
#: longer holds: someone moved, cancelled or published it meanwhile; fields:
#: ``status``.
DELIVERY_CHANGED = "delivery_changed"
#: A caller's ``expect_event_date`` no longer holds: another tab moved the draft
#: meanwhile (a calendar draft's move or Undo); fields: ``status``.
POST_CHANGED = "post_changed"
#: A delivery of the post is publishing (or a direct publish holds it): an edit,
#: archive, Back to Draft, media change or delete waits it out
#: (``posts.guards.refuse_if_mid_publish``).
DELIVERY_PUBLISHING = "delivery_publishing"
#: A failed delivery a later delivery to the same account replaced: re-arming
#: it would post the same content there twice (``delivery_supersede``); fields:
#: ``status`` (``superseded``).
DELIVERY_SUPERSEDED = "delivery_superseded"
#: Re-arming this delivery would release the copy approved in an AI app; the
#: owner reviews the copy in the composer first.
APPROVED_COPY_REVIEW = "approved_copy_review"
#: A browser handoff link signs in another account than the browser's live
#: session: the user confirms the switch first; fields: ``email_masked``.
ACCOUNT_SWITCH_REQUIRED = "account_switch_required"
#: The account's email is not verified yet.
EMAIL_NOT_VERIFIED = "email_not_verified"
#: A Studio session is generating; an edit waits until it finishes.
GENERATION_IN_PROGRESS = "generation_in_progress"
#: A Studio save could not take or keep its edit lease, or commit; retry.
SAVE_UNAVAILABLE = "save_unavailable"
#: A Studio post has a scheduled delivery; archiving it would orphan that.
PENDING_DELIVERY = "pending_delivery"
#: An archived Studio post is still being published; delete it after.
POST_PUBLISHING = "post_publishing"
#: The Archive's delete met a post Published shows (it stays there) or one whose
#: delete would drop a delivery record (part of it went out).
POST_DELIVERED = "post_delivered"
#: A connect or an X sign-in came back with a state that is unknown, used, expired or another user's.
OAUTH_STATE_INVALID = "oauth_state_invalid"
#: Mail to the address bounces (``is_suppressed``): a verification letter is not sent there.
EMAIL_BOUNCES = "email_bounces"
#: The account owns the most chats it may (``MAX_SESSIONS_PER_USER``).
CHAT_COUNT_LIMIT = "chat_count_limit"
#: A project with a post on its way out is not deleted until that ends.
PROJECT_PUBLISHING = "project_publishing"
#: A chat with no message yet gets no share link.
CHAT_EMPTY = "chat_empty"
#: The Archive's delete met a post no longer archived (restored to Draft or
#: rescheduled since the list loaded): it is not deleted.
POST_NOT_ARCHIVED = "post_not_archived"
#: The draft a Studio board post was saved as is gone (deleted, archived or sent):
#: the board never saves it again as a copy; fields: ``reason``.
SAVED_DRAFT_GONE = "saved_draft_gone"
#: The post to select is not live on the Studio board (archived or unknown).
POST_NOT_SELECTABLE = "post_not_selectable"
#: A Recreate button's turn while several posts are selected: refused, nothing archived or billed.
RECREATE_SEVERAL_SELECTED = "recreate_several_selected"
#: The user already runs ``CHAT_MAX_CONCURRENT`` chats; fields: ``limit``.
CHAT_LIMIT_REACHED = "chat_limit_reached"
#: This chat still has a turn in flight, or a stopped one is still closing.
CHAT_GENERATING = "chat_generating"
#: A Studio edit is still saving into this chat; send again in a moment.
SAVE_IN_PROGRESS = "save_in_progress"
#: Registration with an email that already has an account.
EMAIL_TAKEN = "email_taken"
OWNER_CODE_REFUSED = "owner_code_refused"
MAIL_NOT_SET_UP = "mail_not_set_up"
#: This server's mail refused or failed a letter the user asked for; asking again may work.
MAIL_NOT_SENT = "mail_not_sent"
#: A link to confirm the address of an account that works unconfirmed, opened where that account is not signed in.
SIGN_IN_TO_CONFIRM = "sign_in_to_confirm"
#: A confirmation asked for an address that is confirmed already or never needs it.
NOTHING_TO_CONFIRM = "nothing_to_confirm"
#: A password change whose current password does not match.
CURRENT_PASSWORD_INCORRECT = "current_password_incorrect"
#: The user already has ``MAX_LIVE_KEYS`` working API keys; fields: ``limit``.
API_KEY_LIMIT = "api_key_limit"
#: The API key a sign-out everywhere or password change stopped (its grant's
#: ``token_version`` is behind the user's): a new secret could never work.
API_KEY_STOPPED = "api_key_stopped"
#: A local run's Claude or Codex subscription could not answer (logged out, its limit, the bridge
#: down; ``services/llm/local_ai``): ``detail`` is its own line, said as is; fields: ``provider``,
#: ``state``. A developer machine's alone: production never raises it.
LOCAL_SUBSCRIPTION_REFUSED = "local_subscription_refused"


class CodedHTTPException(HTTPException):
    """An ``HTTPException`` whose response carries ``code`` (and ``fields``) beside ``detail``."""

    def __init__(
        self,
        status_code: int,
        detail: str,
        *,
        code: str,
        fields: Optional[Mapping[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
    ) -> None:
        super().__init__(status_code=status_code, detail=detail, headers=headers)
        self.code = code
        self.fields = dict(fields or {})

    def body(self) -> dict[str, Any]:
        return {**self.fields, "detail": self.detail, "code": self.code}
