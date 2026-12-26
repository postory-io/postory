"""Why a delivery failed, as a code: ``scheduled_posts.failure_code`` and
``publish_tasks.failure_code``.

``last_error`` is prose for the user — rewritten, suffixed ("(2 of 3 parts
published)", "(not retried — reconnect your account)") and sometimes the
platform's own words. A reader that has to decide something (prod-watch's
wall, the MCP reconnect hand-off, an error summary) reads this code instead,
never the sentence.

The rule both tables keep: the code is written in the same commit as
``status = 'failed'`` and is the cause of the row's last failure. It is cleared
wherever the row is re-armed to try again — exactly where ``last_error`` is
cleared — so a row that is pending or publishing never carries one, and a
published (``success``) one only when its chain was stopped part-way by policy
(``tasks/publisher/chain.stop_chain``: part one live, the rest refused).
Rows failed before the column existed have NULL.

The vocabulary is closed: a new failure branch adds its code here, with what it
means, and nowhere else invents one. A leaf module — connectors import it, so it
imports nothing of ours but the edition's words (``edition_text``, a leaf itself).
"""

from fastapi import HTTPException

from app.edition_text import sold

# ── The account itself: only the user can clear these ─────────────────────
#: The platform refused the grant (401/403 on publish or media upload), or the
#: connection's token is already known dead (expired / revoked / refresh
#: failed) and the due row was failed without a call. Reconnecting fixes it.
AUTH = "auth"
#: A legacy X connection blocked by the OAuth 2.0 migration gate (409
#: ``x_reauth_required``). Reconnecting fixes it.
X_REAUTH_REQUIRED = "x_reauth_required"
#: Threads answered Meta code 10 on a reply-chain container: the grant lacks
#: reply permission. Reconnecting fixes it.
REPLY_PERMISSION = "reply_permission"
#: The platform bars this account from posting — X's 403 "You are not permitted
#: to perform this action." on POST /2/tweets, or a Threads write refused while
#: its publishing-limit read answers for the same token. Reconnecting does NOT
#: fix it; it is a restriction on the account.
ACCOUNT_RESTRICTED = "account_restricted"
#: The connection row is gone: deleted before or during the delivery.
CONNECTION_MISSING = "connection_missing"

# ── The platform refused this post ─────────────────────────────────────────
#: Any other 4xx from a platform (duplicate content, media rejected, text too
#: long, …). Terminal: retrying the same post will not help.
CLIENT_ERROR = "client_error"
#: The platform's rate or daily-publishing limit (HTTP 429, or Threads'
#: publishing quota read as used up).
RATE_LIMITED = "rate_limited"

# ── Transient, but out of attempts ─────────────────────────────────────────
#: A 5xx, timeout, network error or unexpected exception that was still failing
#: when no retry was left — or when none was safe (a partial thread without a
#: checkpoint row, which a retry would double-post).
RETRIES_EXHAUSTED = "retries_exhausted"
#: The direct-publish task crashed outside its publish block (setup, a soft time
#: limit, an error while handling an error) — or a connector could not read the
#: post's own media from our storage, still failing when no retry was left
#: (``exhausted_code``), or its saved post was gone when the task started
#: (``publisher/direct._post_gone``): nothing reached the platform.
INTERNAL_ERROR = "internal_error"
#: The reaper failed a direct-publish row whose attempt stalled past its limit
#: (worker lost, or the task never started).
REAPED = "reaped"
#: The direct-publish task could not be handed to the queue at all.
DISPATCH_FAILED = "dispatch_failed"

# ── Ours, by policy ────────────────────────────────────────────────────────
#: Our own 403 from ``require_mcp_delivery``: the AI app that queued this
#: delivery is paused, revoked or its approval went stale. The account is fine.
AI_APP_NOT_AUTHORIZED = "ai_app_not_authorized"
#: A pending direct delivery cancelled because its AI-app grant was revoked or
#: lost its publish scope (``publish_tasks`` has no 'cancelled').
AI_APP_REVOKED = "ai_app_revoked"
#: A repeating post's queued delivery that Publish now replaced (``publish/takeover``),
#: on a ``cancelled`` row: the account went out early and stays in the series
#: (``posts/repeat``). No failure.
PUBLISHED_NOW = "published_now"
#: A direct AI-app reply still paced out after its last defer
#: (``publish_tasks`` has no 'skipped').
REPLY_PACED = "reply_paced"
#: A direct delivery the owner cancelled before its upload started
#: (``async_delivery.cancel_abandons``): the network made nothing
#: (``publish_tasks`` has no 'cancelled').
CANCELLED = "cancelled"
#: The owner is out of publish credits on a per-publish plan.
CREDITS_EXHAUSTED = "credits_exhausted"
#: The delivery is past what the account has and it cannot buy more: the trial's
#: posts on X or its credits are used up, or there is no plan.
#: Starting or choosing a plan fixes it.
PLAN_NEEDED = "plan_needed"
#: The channel stayed past the plan's channels (suspended) a day after the post was due
#: (``paused_channel_deliveries``). Bringing the channel back fixes it.
CHANNEL_PAUSED = "channel_paused"
#: The connection's platform is not one we publish to.
UNSUPPORTED_PLATFORM = "unsupported_platform"
#: An attachment the delivery names is gone — the owner deleted it (or it
#: expired) after the delivery was scheduled or its parts were frozen — so
#: ``publish/media_selection.load_publish_media`` refused the send rather than
#: post the text alone. Ours, not the platform's: nothing reached it.
#: Re-attaching the media fixes it.
MEDIA_UNAVAILABLE = "media_unavailable"
#: The network took the send and never said whether it made the post, and gives
#: no way to look it up (Telegram, Discord, TikTok). It may be live, so nothing
#: sends it again but a person who checked the account.
OUTCOME_UNCONFIRMED = "outcome_unconfirmed"

# ── Postory Cloud, which sends for one's own copy linked to it ─────────────
#: It did not answer until well after the post's time (``cloud_link/deliveries.give_up``).
CLOUD_UNREACHABLE = "cloud_unreachable"
#: The key this copy is linked by was stopped, or may not publish.
CLOUD_KEY_STOPPED = "cloud_key_stopped"
#: The account there has no plan or no credits for this post.
CLOUD_PLAN_NEEDED = "cloud_plan_needed"
#: The post reached it when its time was long past.
CLOUD_TOO_LATE = "cloud_too_late"
#: It did not take the post for another reason, said in ``last_error``.
CLOUD_REFUSED = "cloud_refused"

FAILURE_CODES = frozenset({
    AUTH, X_REAUTH_REQUIRED, REPLY_PERMISSION, ACCOUNT_RESTRICTED,
    CONNECTION_MISSING, CLIENT_ERROR, RATE_LIMITED, RETRIES_EXHAUSTED,
    INTERNAL_ERROR, REAPED, DISPATCH_FAILED, AI_APP_NOT_AUTHORIZED,
    AI_APP_REVOKED, REPLY_PACED, CREDITS_EXHAUSTED, UNSUPPORTED_PLATFORM,
    MEDIA_UNAVAILABLE, OUTCOME_UNCONFIRMED, CANCELLED, PLAN_NEEDED, CHANNEL_PAUSED,
    PUBLISHED_NOW,
    CLOUD_UNREACHABLE, CLOUD_KEY_STOPPED, CLOUD_PLAN_NEEDED, CLOUD_TOO_LATE, CLOUD_REFUSED,
})

#: The fixed sentence for each of them, wherever a failure is told.
CLOUD_TEXT = {
    CLOUD_UNREACHABLE: "Postory Cloud didn't answer in time. Check the link in Settings, then try again.",
    CLOUD_KEY_STOPPED: "Postory Cloud no longer accepts this copy's key. Link the copy again in Settings, then try again.",
    CLOUD_PLAN_NEEDED: "The Postory Cloud account needs a plan or more credits for this post. Check it there, then try again.",
    CLOUD_TOO_LATE: "This post reached Postory Cloud after its time had passed. Schedule it again.",
    CLOUD_REFUSED: "Postory Cloud didn't take this post. Check the post and its channel, then try again.",
}

#: The failures only paying clears: credits, or a plan.
UNPAID = frozenset({CREDITS_EXHAUSTED, PLAN_NEEDED})


def with_failure_code(exc: HTTPException, failure_code: str) -> HTTPException:
    """Tag a refusal the connector has already classified, and return it to be
    raised: ``raise with_failure_code(HTTPException(...), ACCOUNT_RESTRICTED)``.
    The publisher reads ``failure_code`` off it instead of the detail sentence.
    The ``HTTPException(...)`` call stays literal at the raise site, where the
    server-strings fixture scans its detail."""
    if failure_code not in FAILURE_CODES:
        raise ValueError(f"unknown failure code {failure_code!r}")
    exc.failure_code = failure_code
    return exc


# ── Why the platform refused the media: a reason beside CLIENT_ERROR ──────
# The row's code stays CLIENT_ERROR (terminal, no retry); the reason only words
# the user's alert (``publish_failure_alert.alert_reason`` and the front's
# notificationCopy). Each is mapped from the platform's own fixed code, never
# from its text. Threads: the container's ``error_message``.
#: INVALID_DURATION — longer than Threads' 5 minutes.
THREADS_VIDEO_TOO_LONG = "threads_video_too_long"
#: FAILED_PROCESSING_VIDEO — container, codec, moov position, width or fps.
THREADS_VIDEO_FORMAT = "threads_video_format"
#: FAILED_PROCESSING_AUDIO, INVALID_AUDIO_CHANNELS, INVALID_AUDIO_CHANNEL_LAYOUT.
THREADS_AUDIO_FORMAT = "threads_audio_format"
#: FAILED_DOWNLOADING_VIDEO — Threads could not fetch the file from us.
THREADS_VIDEO_DOWNLOAD = "threads_video_download"
#: INVALID_ASPEC_RATIO (Meta's spelling).
THREADS_ASPECT_RATIO = "threads_aspect_ratio"
#: INVALID_BIT_RATE — over 100 Mbps.
THREADS_BIT_RATE = "threads_bit_rate"
#: INVALID_FRAME_RATE — outside 23–60 fps.
THREADS_FRAME_RATE = "threads_frame_rate"

# TikTok: an init refusal's ``error.code`` or a FAILED transfer's
# ``fail_reason`` (``connectors/tiktok.TIKTOK_REASONS``).
#: spam_risk_too_many_posts, reached_active_user_cap, spam_risk_too_many_pending_share.
TIKTOK_POSTING_LIMIT = "tiktok_posting_limit"
#: spam_risk_user_banned_from_posting.
TIKTOK_ACCOUNT_BANNED = "tiktok_account_banned"
#: privacy_level_option_mismatch — the account no longer offers the audience the post has.
TIKTOK_PRIVACY_CHANGED = "tiktok_privacy_changed"
#: unaudited_client_can_only_post_to_private_accounts — until TikTok's audit.
TIKTOK_PRIVATE_ACCOUNT_REQUIRED = "tiktok_private_account_required"
#: The four media checks below before they had a reason each; kept so a stored row still reads.
TIKTOK_MEDIA_FORMAT = "tiktok_media_format"
#: frame_rate_check_failed.
TIKTOK_FRAME_RATE = "tiktok_frame_rate"
#: duration_check_failed — over 10 minutes, or the creator's own lower limit.
TIKTOK_DURATION = "tiktok_duration"
#: picture_size_check_failed.
TIKTOK_PHOTO_SIZE = "tiktok_photo_size"
#: file_format_check_failed.
TIKTOK_FILE_FORMAT = "tiktok_file_format"
#: video_pull_failed, photo_pull_failed, url_ownership_unverified — TikTok could not fetch it from us.
TIKTOK_MEDIA_DOWNLOAD = "tiktok_media_download"
#: spam_risk_text, spam_risk.
TIKTOK_SPAM_TEXT = "tiktok_spam_text"
#: app_version_check_failed — an inbox photo post needs TikTok app 31.8+.
TIKTOK_APP_UPDATE = "tiktok_app_update"
#: publish_cancelled.
TIKTOK_CANCELLED = "tiktok_cancelled"

# Pinterest: the refusal body's numeric ``code`` (``connectors/pinterest.refused``).
#: 29 on POST /pins — the app has only Trial access, which may not create Pins
#: in production until Pinterest grants Standard access. Not the user's fault.
PINTEREST_TRIAL_ACCESS = "pinterest_trial_access"
#: 15 on POST /pins — the board was made while Postory ran on Pinterest's
#: sandbox API, and Pinterest takes no production Pins on it.
PINTEREST_SANDBOX_BOARD = "pinterest_sandbox_board"

# YouTube: ``error.errors[0].reason`` or the video's ``uploadStatus``
# (``connectors/youtube_publish``).
#: youtubeSignupRequired — the Google account has no channel.
YOUTUBE_NO_CHANNEL = "youtube_no_channel"
#: A video over 15 minutes on a channel whose ``longUploadsStatus`` is not ``allowed``.
YOUTUBE_LONG_VIDEO = "youtube_long_video"
#: uploadLimitExceeded still answered after the delivery's 24-hour pauses.
YOUTUBE_UPLOAD_LIMIT = "youtube_upload_limit"
#: The upload session ended after its last byte was sent with no answer: the
#: video may exist, so Postory does not upload it twice.
YOUTUBE_UPLOAD_UNCONFIRMED = "youtube_upload_unconfirmed"
#: uploadStatus rejected (a duplicate, a copyright or terms claim).
YOUTUBE_REJECTED = "youtube_rejected"
#: uploadStatus failed or processingStatus failed/terminated.
YOUTUBE_PROCESSING_FAILED = "youtube_processing_failed"

# Snapchat: the refusal's ``error_code`` or a Spotlight's review ``status``
# (``connectors/snapchat_publish``).
#: The link is no full address, or Snap would not take it (unsafe, spam).
SNAPCHAT_LINK = "snapchat_link"
#: A link on a video that is not vertical 9:16.
SNAPCHAT_LINK_VERTICAL = "snapchat_link_vertical"
#: MEDIA_INVALID.
SNAPCHAT_MEDIA = "snapchat_media"
#: The Spotlight's review ended REJECTED.
SNAPCHAT_REJECTED = "snapchat_rejected"

# Instagram: the refusal's ``error_subcode`` (``connectors/instagram_graph``).
#: 2207081 with code 10 (which alone means "no permission") — the account has
#: fewer followers than Instagram asks of one that makes trial reels.
INSTAGRAM_TRIAL_FOLLOWERS = "instagram_trial_followers"

MEDIA_REASONS = frozenset({
    THREADS_VIDEO_TOO_LONG, THREADS_VIDEO_FORMAT, THREADS_AUDIO_FORMAT,
    THREADS_VIDEO_DOWNLOAD, THREADS_ASPECT_RATIO, THREADS_BIT_RATE,
    THREADS_FRAME_RATE,
    TIKTOK_POSTING_LIMIT, TIKTOK_ACCOUNT_BANNED, TIKTOK_PRIVACY_CHANGED,
    TIKTOK_PRIVATE_ACCOUNT_REQUIRED, TIKTOK_MEDIA_FORMAT, TIKTOK_MEDIA_DOWNLOAD,
    TIKTOK_SPAM_TEXT, TIKTOK_APP_UPDATE, TIKTOK_CANCELLED,
    TIKTOK_FRAME_RATE, TIKTOK_DURATION, TIKTOK_PHOTO_SIZE, TIKTOK_FILE_FORMAT,
    PINTEREST_TRIAL_ACCESS, PINTEREST_SANDBOX_BOARD,
    YOUTUBE_NO_CHANNEL, YOUTUBE_LONG_VIDEO, YOUTUBE_UPLOAD_LIMIT, YOUTUBE_UPLOAD_UNCONFIRMED,
    YOUTUBE_REJECTED, YOUTUBE_PROCESSING_FAILED,
    SNAPCHAT_LINK, SNAPCHAT_LINK_VERTICAL, SNAPCHAT_MEDIA, SNAPCHAT_REJECTED,
    INSTAGRAM_TRIAL_FOLLOWERS,
})

#: The fixed sentence for each media reason, on a ``client_error`` row: the
#: failure alert (``publish_failure_alert.alert_reason``) and the MCP delivery
#: reads (``publish/error_summary.public_delivery_error``) both say it. Worded
#: like the front's ``mediaRejectionReason``.
MEDIA_REASON_TEXT = {
    THREADS_VIDEO_TOO_LONG: (
        "Threads rejected the video: it is longer than Threads allows (5 minutes max)."
    ),
    THREADS_VIDEO_FORMAT: (
        "Threads could not process the video. Threads needs an MP4 or MOV file with "
        "H.264 or HEVC video and AAC audio, the moov atom at the front (fast-start)."
    ),
    THREADS_AUDIO_FORMAT: (
        "Threads could not process the video's audio. Threads needs AAC audio, "
        "mono or stereo, at most 48 kHz."
    ),
    THREADS_VIDEO_DOWNLOAD: "Threads could not download the video.",
    THREADS_ASPECT_RATIO: (
        "Threads rejected the video's aspect ratio. Threads accepts up to 10:1 and "
        "recommends 9:16."
    ),
    THREADS_BIT_RATE: (
        "Threads rejected the video's bitrate. Threads allows at most 100 Mbps."
    ),
    THREADS_FRAME_RATE: (
        "Threads rejected the video's frame rate. Threads needs 23-60 fps."
    ),
    TIKTOK_POSTING_LIMIT: (
        "TikTok isn't letting this account post right now: it reached TikTok's "
        "posting limit. Try again later."
    ),
    TIKTOK_ACCOUNT_BANNED: (
        "TikTok has barred this account from posting. Check the account in TikTok."
    ),
    TIKTOK_PRIVACY_CHANGED: (
        "Your TikTok account's privacy settings changed. Open the post's TikTok "
        "settings and choose who can view it again."
    ),
    TIKTOK_PRIVATE_ACCOUNT_REQUIRED: sold(
        "Until TikTok approves Postory's app, only private TikTok accounts can post "
        "from Postory. Make your TikTok account private to post from Postory for now.",
        "Until TikTok audits this server's TikTok app, only private TikTok accounts can post "
        "through it. Make your TikTok account private to post for now; the app's audit is "
        "asked for in TikTok's developer portal.",
    ),
    TIKTOK_MEDIA_FORMAT: (
        "TikTok rejected the media. TikTok needs an MP4, MOV or WebM video at "
        "23-60 fps and 360-4096 px, or JPEG, PNG or WebP photos up to 20 MB."
    ),
    TIKTOK_FRAME_RATE: "TikTok rejected the video's frame rate. TikTok needs 23–60 fps.",
    TIKTOK_DURATION: (
        "TikTok rejected the video's length. TikTok allows videos up to 10 minutes, "
        "and your account's own limit may be lower."
    ),
    TIKTOK_PHOTO_SIZE: (
        "TikTok rejected the photo's size. TikTok needs JPEG, PNG or WebP photos up to "
        "20 MB and at most 1080p."
    ),
    TIKTOK_FILE_FORMAT: (
        "TikTok rejected the file format. TikTok needs an MP4, MOV or WebM video, "
        "or JPEG, PNG or WebP photos."
    ),
    TIKTOK_MEDIA_DOWNLOAD: "TikTok could not download the media from Postory. Try publishing again.",
    TIKTOK_SPAM_TEXT: "TikTok flagged this post as spam. Edit the caption, then try again.",
    TIKTOK_APP_UPDATE: (
        "Update the TikTok app to version 31.8 or later to get photo posts in your "
        "TikTok inbox, then try again."
    ),
    TIKTOK_CANCELLED: "The post was cancelled in TikTok before it was published.",
    PINTEREST_TRIAL_ACCESS: "Pinterest hasn't enabled publishing for Postory yet.",
    PINTEREST_SANDBOX_BOARD: "Pinterest won't add Pins to this board: it was made in Pinterest's test mode. Pick or create another board.",
    YOUTUBE_NO_CHANNEL: "This Google account has no YouTube channel. Create one in YouTube, then reconnect it.",
    YOUTUBE_LONG_VIDEO: (
        "This channel can't upload videos longer than 15 minutes yet. Verify the channel in YouTube, "
        "then try again."
    ),
    YOUTUBE_UPLOAD_LIMIT: "This channel reached YouTube's upload limit. Try again tomorrow.",
    YOUTUBE_UPLOAD_UNCONFIRMED: (
        "YouTube didn't confirm the upload. Check your channel for the video before you try again."
    ),
    YOUTUBE_REJECTED: "YouTube rejected the video. Check it in YouTube Studio.",
    YOUTUBE_PROCESSING_FAILED: "YouTube couldn't process the video. Check the file, then try again.",
    SNAPCHAT_LINK: "Snapchat didn't accept the link. Use another one or remove it, then try again.",
    SNAPCHAT_LINK_VERTICAL: "Snapchat takes a link only on a vertical 9:16 video. Remove the link or change the video.",
    SNAPCHAT_MEDIA: "Snapchat couldn't use this file. Check the video or photo, then try again.",
    SNAPCHAT_REJECTED: "Snapchat's review rejected this Spotlight. Check it in Snapchat before you try again.",
    INSTAGRAM_TRIAL_FOLLOWERS: (
        "Instagram needs more followers on this account before it can post a trial reel. "
        "Turn off Trial reel in the post's Instagram settings, then try again."
    ),
}


def may_be_live(failure_code: str | None, media_reason: str | None) -> bool:
    """Whether a failed delivery may have gone out: the network never confirmed it."""
    return failure_code == OUTCOME_UNCONFIRMED or (
        failure_code == CLIENT_ERROR and media_reason == YOUTUBE_UPLOAD_UNCONFIRMED)


def with_media_reason(exc: HTTPException, reason: str | None) -> HTTPException:
    """Tag a media refusal with why the platform refused it (None: unknown)."""
    if reason is not None and reason not in MEDIA_REASONS:
        raise ValueError(f"unknown media reason {reason!r}")
    exc.media_reason = reason
    return exc


def carried_media_reason(exc) -> str | None:
    """The media reason a connector put on the exception, if it is one of ours."""
    reason = getattr(exc, "media_reason", None)
    return reason if reason in MEDIA_REASONS else None


def carried_code(exc) -> str | None:
    """The code a connector put on the exception, if it is one of ours."""
    code = getattr(exc, "failure_code", None)
    return code if code in FAILURE_CODES else None


def exhausted_code(exc) -> str:
    """The code of a transient failure still failing when no retry was left:
    the one a connector put on it (ours, e.g. our storage unreadable), else
    ``RETRIES_EXHAUSTED`` — the platform did not answer."""
    return carried_code(exc) or RETRIES_EXHAUSTED


def client_failure_code(exc) -> str:
    """The code of a terminal 4xx the publisher did not take as auth."""
    from app.services.x_connector_auth import X_REAUTH_CODE

    carried = carried_code(exc)
    if carried:
        return carried
    detail = getattr(exc, "detail", None)
    if isinstance(detail, dict) and detail.get("code") == X_REAUTH_CODE:
        return X_REAUTH_REQUIRED
    if getattr(exc, "status_code", None) == 429:
        return RATE_LIMITED
    return CLIENT_ERROR
