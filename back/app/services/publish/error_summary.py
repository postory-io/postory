"""Safe public delivery errors; raw provider diagnostics stay in storage.

Provider messages can contain arbitrary credentials, URLs, response bodies or
post text, and ``last_error`` is rewritten prose no one fixes. So the cause is
read from the row's ``failure_code`` (``services/publish_failure_codes``) and a
row's ``status``, never from the text, and only fixed prose is
emitted, never any portion of the upstream message.
"""

from typing import Optional

from app.services import publish_failure_codes as codes

#: The public text for a delivery the account itself stopped.
RECONNECT_ERROR = "The account needs to be reconnected in Postory before retrying."
#: What a delivery stopped part-way says before its code's reason: its status
#: is ``published``/``success`` (part one is live) and its code is why the
#: rest did not go out (``tasks/publisher/chain.stop_chain``).
STOPPED_PREFIX = "The thread stopped part-way: the published parts stay live, the rest was not sent."
#: The same row when what failed is a comment added after the post went out (``added_comment.failed``).
COMMENT_PREFIX = "The post is live. The comment added to it was not sent."
#: Its reasons where the post's own text would read as the post's failure.
_COMMENT_TEXT_BY_CODE = {
    codes.CLIENT_ERROR: "The platform rejected the comment. Check its text before adding it again.",
    codes.OUTCOME_UNCONFIRMED: (
        "The platform did not confirm whether the comment went out. Check the post there before adding it again."
    ),
    codes.CHANNEL_PAUSED: "The channel was paused when the comment was due. The user brings it back in Postory's Channels settings.",
}
#: A failed row with no code: failed before ``failure_code`` existed.
GENERIC_ERROR = (
    "The delivery failed. Review its status in Postory before retrying; "
    "raw provider details are withheld."
)

#: Codes only the user can clear by reconnecting the account:
#: ``mcp/reconnect.reconnect_for_delivery`` hands over the link for these. An X
#: 403 on a media upload is ``AUTH`` too, and deliberately leaves the connection
#: unmarked (``x_connector_media._raise_if_media_auth_error``), so on that row
#: only this code carries the fact.
RECONNECT_FAILURE_CODES = frozenset({
    codes.AUTH, codes.X_REAUTH_REQUIRED, codes.REPLY_PERMISSION, codes.CONNECTION_MISSING,
})

_AI_APP_ERROR = (
    "Delivery authorization is no longer valid. Review the account permissions "
    "and approve a new attempt in Postory."
)
_TEXT_BY_CODE = {
    codes.ACCOUNT_RESTRICTED: (
        "The platform does not let this account post right now. Reconnecting will "
        "not help; check the account on the platform."
    ),
    codes.CLIENT_ERROR: "The platform rejected the post. Check the draft in Postory before retrying.",
    codes.RATE_LIMITED: "The platform rate limit was reached. Wait before retrying.",
    codes.RETRIES_EXHAUSTED: (
        "The platform could not be reached after several attempts. Check the "
        "delivery status before retrying."
    ),
    codes.INTERNAL_ERROR: "The delivery stopped on an error in Postory. Check its status before retrying.",
    codes.REAPED: "The delivery stalled and was stopped. Check its status before retrying.",
    codes.DISPATCH_FAILED: "The delivery could not be queued. Try again later.",
    codes.AI_APP_NOT_AUTHORIZED: _AI_APP_ERROR,
    codes.AI_APP_REVOKED: _AI_APP_ERROR,
    codes.REPLY_PACED: "The reply was held back by reply pacing and not sent. Try again later.",
    codes.CREDITS_EXHAUSTED: "The account is out of publish credits. Add credits in Postory before retrying.",
    codes.PLAN_NEEDED: "This post needs a paid plan. The user chooses or starts one in Postory's Billing, then retries.",
    codes.CHANNEL_PAUSED: (
        "The channel was paused when the post was due: it is past the channels the plan includes. "
        "The user brings it back in Postory's Channels settings, then retries."
    ),
    codes.UNSUPPORTED_PLATFORM: "Postory does not publish to this platform.",
    codes.MEDIA_UNAVAILABLE: (
        "An image or video on this post was removed before it went out, so "
        "nothing was posted. Re-attach it in Postory before retrying."
    ),
    codes.OUTCOME_UNCONFIRMED: (
        "The platform did not confirm whether the post went out. Check the account "
        "before publishing it again."
    ),
    codes.CANCELLED: "The delivery was cancelled before its upload started, so nothing was posted.",
    codes.PUBLISHED_NOW: "The user published this now, so its scheduled delivery was cancelled.",
    **codes.CLOUD_TEXT,
}


def public_delivery_error(
    failure_code: Optional[str],
    last_error: Optional[str],
    status: Optional[str] = None,
    media_reason: Optional[str] = None,
    *,
    comment: bool = False,
) -> Optional[str]:
    """The fixed public text for a row's failure, or None when it has none.

    ``last_error`` is read only for whether it is set — never its words. A
    ``client_error`` whose media the platform refused for a known reason (the
    row's ``media_reason``, from the platform's fixed code) says why, in the
    same words as the failure alert; an unknown reason keeps the generic line.
    A ``published``/``success`` row with a code stopped part-way: its reason
    follows :data:`STOPPED_PREFIX`, or :data:`COMMENT_PREFIX` when ``comment`` is what failed.
    """
    if not failure_code and not last_error:
        return None
    if comment:
        why = (
            _COMMENT_TEXT_BY_CODE.get(failure_code)
            or (RECONNECT_ERROR if failure_code in RECONNECT_FAILURE_CODES else _TEXT_BY_CODE.get(failure_code))
        )
        return f"{COMMENT_PREFIX} {why}" if why else COMMENT_PREFIX
    if failure_code in _TEXT_BY_CODE and status in ("published", "success"):
        return f"{STOPPED_PREFIX} {_TEXT_BY_CODE[failure_code]}"
    if failure_code == codes.CLIENT_ERROR and media_reason in codes.MEDIA_REASON_TEXT:
        return codes.MEDIA_REASON_TEXT[media_reason]
    if failure_code in RECONNECT_FAILURE_CODES:
        return RECONNECT_ERROR
    if failure_code in _TEXT_BY_CODE:
        return _TEXT_BY_CODE[failure_code]
    if status == "cancelled":
        return "The delivery was cancelled."
    if status == "skipped":
        return "The delivery was skipped and did not go out."
    return GENERIC_ERROR
