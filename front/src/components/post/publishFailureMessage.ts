import type { IntlShape } from "react-intl"

import type { PublishTaskStatus } from "@/services/publish-tasks"
import { cloudLines } from "@/lib/cloudLines"

type FormatMessage = IntlShape["formatMessage"]

/**
 * The codes a failed delivery carries (`back/app/services/publish_failure_codes.py`,
 * the one owner of the vocabulary). Reconnecting the account fixes these.
 */
const RECONNECT_CODES = new Set(["auth", "x_reauth_required", "reply_permission", "connection_missing"])

/** A delivery that went out with a note for its owner (`delivery_note`, `back/app/services/publish/async_delivery.py`
 *  `SHOWN_NOTES`): YouTube kept the video but refused its cover. Read from the code, never text. */
export function deliveryNoteMessage(note: string | null | undefined, formatMessage: FormatMessage): string | null {
  switch (note) {
    case "thumbnail_refused":
      return formatMessage({ id: "publish.note.thumbnail_refused", defaultMessage: "YouTube didn't accept the cover — verify the channel's phone number in YouTube Studio." })
    default:
      return null
  }
}

/** Whether this failure is the account's: offer Reconnect. */
export function needsReconnect(task: Pick<PublishTaskStatus, "is_auth_error" | "failure_code">): boolean {
  return Boolean(task.is_auth_error) || RECONNECT_CODES.has(task.failure_code ?? "")
}

/** Why Postory Cloud did not send a post of one's own copy linked to it. Null for any other code. */
export function cloudFailureMessage(code: string | null | undefined, formatMessage: FormatMessage): string | null {
  switch (code) {
    case "cloud_unreachable":
      return formatMessage({ id: "publish_failures.cloud.unreachable", defaultMessage: "Postory Cloud didn't answer in time. Check the link in Settings, then try again." })
    case "cloud_key_stopped":
      return formatMessage({ id: "publish_failures.cloud.key_stopped", defaultMessage: "Postory Cloud no longer accepts this copy's key. Link the copy again in Settings, then try again." })
    case "cloud_plan_needed":
      return formatMessage({ id: "publish_failures.cloud.plan_needed", defaultMessage: "The Postory Cloud account needs a plan or more credits for this post. Check it there, then try again." })
    case "cloud_too_late":
      return formatMessage({ id: "publish_failures.cloud.too_late", defaultMessage: "This post reached Postory Cloud after its time had passed. Schedule it again." })
    case "cloud_refused":
      return formatMessage({ id: "publish_failures.cloud.refused", defaultMessage: "Postory Cloud didn't take this post. Check the post and its channel, then try again." })
    default:
      return null
  }
}

function causeMessage(code: string | null | undefined, formatMessage: FormatMessage): string | null {
  switch (code) {
    case "auth":
    case "x_reauth_required":
    case "reply_permission":
    case "connection_missing":
      return formatMessage({ id: "publish_results.reconnect_then_retry", defaultMessage: "Reconnect this channel, then retry." })
    case "account_restricted":
      return formatMessage({ id: "publish_failures.code.account_restricted", defaultMessage: "The platform isn't letting this channel post right now. Reconnecting won't help, so check the account on the platform." })
    case "client_error":
      return formatMessage({ id: "publish_failures.code.client_error", defaultMessage: "The platform rejected this post. Check its text and media, then retry." })
    case "rate_limited":
      return formatMessage({ id: "publish_failures.code.rate_limited", defaultMessage: "The platform's posting limit was reached. Wait a while, then retry." })
    case "retries_exhausted":
      return formatMessage({ id: "publish_failures.code.retries_exhausted", defaultMessage: "The platform didn't respond after several tries. Retry in a few minutes." })
    case "outcome_unconfirmed":
      return formatMessage({ id: "publish_failures.code.outcome_unconfirmed", defaultMessage: "The platform didn't confirm whether the post went out. Check the account before you publish it again." })
    case "internal_error":
    case "reaped":
    case "dispatch_failed":
      return formatMessage({ id: "publish_failures.code.internal_error", defaultMessage: "Publishing stopped on our side. Retry in a moment." })
    case "ai_app_not_authorized":
    case "ai_app_revoked":
      return formatMessage({ id: "publish_failures.code.ai_app", defaultMessage: "The AI agent that sent this post may no longer publish. Approve it again in Postory, then retry." })
    case "reply_paced":
      return formatMessage({ id: "publish_failures.code.reply_paced", defaultMessage: "This reply was held back to keep replies paced. Retry later." })
    case "credits_exhausted":
      return formatMessage({ id: "publish_failures.code.credits_exhausted", defaultMessage: "Not enough credits to publish. Add credits, then retry." })
    case "plan_needed":
      return cloudLines.publishPlanNeeded?.(formatMessage) ?? null
    case "channel_paused":
      return formatMessage({ id: "publish_failures.code.channel_paused", defaultMessage: "This channel was paused when the post was due. Bring the channel back, then retry." })
    case "unsupported_platform":
      return formatMessage({ id: "publish_failures.code.unsupported_platform", defaultMessage: "Postory can't publish to this platform." })
    case "media_unavailable":
      return formatMessage({ id: "publish_failures.code.media_unavailable", defaultMessage: "An image or video on this post was removed before it went out. Re-attach it, then retry." })
    case "cancelled":
      return formatMessage({ id: "publish_failures.code.cancelled", defaultMessage: "You cancelled this post before its upload started, so nothing was posted." })
    default:
      return cloudFailureMessage(code, formatMessage)
  }
}

/**
 * Why the platform refused the media, beside `client_error`: the server's
 * `media_reason` (`back/app/services/publish_failure_codes.py`), mapped from
 * the platform's own fixed code — never its text. Null when unknown.
 */
export function mediaRejectionReason(reason: string | null | undefined, formatMessage: FormatMessage): string | null {
  switch (reason) {
    case "threads_video_too_long":
      return formatMessage({ id: "notifications.copy.post_failed.media.threads_video_too_long", defaultMessage: "Threads rejected the video: it is longer than Threads allows (5 minutes max)." })
    case "threads_video_format":
      return formatMessage({ id: "notifications.copy.post_failed.media.threads_video_format", defaultMessage: "Threads could not process the video. Threads needs an MP4 or MOV file with H.264 or HEVC video and AAC audio, the moov atom at the front (fast-start)." })
    case "threads_audio_format":
      return formatMessage({ id: "notifications.copy.post_failed.media.threads_audio_format", defaultMessage: "Threads could not process the video's audio. Threads needs AAC audio, mono or stereo, at most 48 kHz." })
    case "threads_video_download":
      return formatMessage({ id: "notifications.copy.post_failed.media.threads_video_download", defaultMessage: "Threads could not download the video." })
    case "threads_aspect_ratio":
      return formatMessage({ id: "notifications.copy.post_failed.media.threads_aspect_ratio", defaultMessage: "Threads rejected the video's aspect ratio. Threads accepts up to 10:1 and recommends 9:16." })
    case "threads_bit_rate":
      return formatMessage({ id: "notifications.copy.post_failed.media.threads_bit_rate", defaultMessage: "Threads rejected the video's bitrate. Threads allows at most 100 Mbps." })
    case "threads_frame_rate":
      return formatMessage({ id: "notifications.copy.post_failed.media.threads_frame_rate", defaultMessage: "Threads rejected the video's frame rate. Threads needs 23-60 fps." })
    case "tiktok_posting_limit":
      return formatMessage({ id: "notifications.copy.post_failed.media.tiktok_posting_limit", defaultMessage: "TikTok isn't letting this account post right now: it reached TikTok's posting limit. Try again later." })
    case "tiktok_account_banned":
      return formatMessage({ id: "notifications.copy.post_failed.media.tiktok_account_banned", defaultMessage: "TikTok has barred this account from posting. Check the account in TikTok." })
    case "tiktok_privacy_changed":
      return formatMessage({ id: "notifications.copy.post_failed.media.tiktok_privacy_changed", defaultMessage: "Your TikTok account's privacy settings changed. Open the post's TikTok settings and choose who can view it again." })
    case "tiktok_private_account_required":
      return formatMessage({ id: "notifications.copy.post_failed.media.tiktok_private_account_required", defaultMessage: "Until TikTok audits your TikTok app, only private TikTok accounts can post through it. Make your TikTok account private to post for now; ask for the app's audit in TikTok's developer portal." })
    case "tiktok_media_format":
      return formatMessage({ id: "notifications.copy.post_failed.media.tiktok_media_format", defaultMessage: "TikTok rejected the media. TikTok needs an MP4, MOV or WebM video at 23-60 fps and 360-4096 px, or JPEG, PNG or WebP photos up to 20 MB." })
    case "tiktok_frame_rate":
      return formatMessage({ id: "notifications.copy.post_failed.media.tiktok_frame_rate", defaultMessage: "TikTok rejected the video's frame rate. TikTok needs 23–60 fps." })
    case "tiktok_duration":
      return formatMessage({ id: "notifications.copy.post_failed.media.tiktok_duration", defaultMessage: "TikTok rejected the video's length. TikTok allows videos up to 10 minutes, and your account's own limit may be lower." })
    case "tiktok_photo_size":
      return formatMessage({ id: "notifications.copy.post_failed.media.tiktok_photo_size", defaultMessage: "TikTok rejected the photo's size. TikTok needs JPEG, PNG or WebP photos up to 20 MB and at most 1080p." })
    case "tiktok_file_format":
      return formatMessage({ id: "notifications.copy.post_failed.media.tiktok_file_format", defaultMessage: "TikTok rejected the file format. TikTok needs an MP4, MOV or WebM video, or JPEG, PNG or WebP photos." })
    case "tiktok_media_download":
      return formatMessage({ id: "notifications.copy.post_failed.media.tiktok_media_download", defaultMessage: "TikTok could not download the media from Postory. Try publishing again." })
    case "tiktok_spam_text":
      return formatMessage({ id: "notifications.copy.post_failed.media.tiktok_spam_text", defaultMessage: "TikTok flagged this post as spam. Edit the caption, then try again." })
    case "tiktok_app_update":
      return formatMessage({ id: "notifications.copy.post_failed.media.tiktok_app_update", defaultMessage: "Update the TikTok app to version 31.8 or later to get photo posts in your TikTok inbox, then try again." })
    case "tiktok_cancelled":
      return formatMessage({ id: "notifications.copy.post_failed.media.tiktok_cancelled", defaultMessage: "The post was cancelled in TikTok before it was published." })
    case "pinterest_trial_access":
      return formatMessage({ id: "notifications.copy.post_failed.media.pinterest_trial_access", defaultMessage: "Pinterest hasn't enabled publishing for Postory yet." })
    case "pinterest_sandbox_board":
      return formatMessage({ id: "notifications.copy.post_failed.media.pinterest_sandbox_board", defaultMessage: "Pinterest won't add Pins to this board: it was made in Pinterest's test mode. Pick or create another board." })
    case "youtube_no_channel":
      return formatMessage({ id: "notifications.copy.post_failed.media.youtube_no_channel", defaultMessage: "This Google account has no YouTube channel. Create one in YouTube, then reconnect it." })
    case "youtube_long_video":
      return formatMessage({ id: "notifications.copy.post_failed.media.youtube_long_video", defaultMessage: "This channel can't upload videos longer than 15 minutes yet. Verify the channel in YouTube, then try again." })
    case "youtube_upload_limit":
      return formatMessage({ id: "notifications.copy.post_failed.media.youtube_upload_limit", defaultMessage: "This channel reached YouTube's upload limit. Try again tomorrow." })
    case "youtube_upload_unconfirmed":
      return formatMessage({ id: "notifications.copy.post_failed.media.youtube_upload_unconfirmed", defaultMessage: "YouTube didn't confirm the upload. Check your channel for the video before you try again." })
    case "youtube_rejected":
      return formatMessage({ id: "notifications.copy.post_failed.media.youtube_rejected", defaultMessage: "YouTube rejected the video. Check it in YouTube Studio." })
    case "youtube_processing_failed":
      return formatMessage({ id: "notifications.copy.post_failed.media.youtube_processing_failed", defaultMessage: "YouTube couldn't process the video. Check the file, then try again." })
    case "snapchat_link":
      return formatMessage({ id: "notifications.copy.post_failed.media.snapchat_link", defaultMessage: "Snapchat didn't accept the link. Use another one or remove it, then try again." })
    case "snapchat_link_vertical":
      return formatMessage({ id: "notifications.copy.post_failed.media.snapchat_link_vertical", defaultMessage: "Snapchat takes a link only on a vertical 9:16 video. Remove the link or change the video." })
    case "snapchat_media":
      return formatMessage({ id: "notifications.copy.post_failed.media.snapchat_media", defaultMessage: "Snapchat couldn't use this file. Check the video or photo, then try again." })
    case "snapchat_rejected":
      return formatMessage({ id: "notifications.copy.post_failed.media.snapchat_rejected", defaultMessage: "Snapchat's review rejected this Spotlight. Check it in Snapchat before you try again." })
    case "instagram_trial_followers":
      return formatMessage({ id: "notifications.copy.post_failed.media.instagram_trial_followers", defaultMessage: "Instagram needs more followers on this account before it can post a trial reel. Turn off Trial reel in the post's Instagram settings, then try again." })
    default:
      return null
  }
}

/** The cause line: a known media reason on a `client_error`, else the code's own line. */
function failureCause(code: string | null | undefined, mediaReason: string | null | undefined, formatMessage: FormatMessage): string | null {
  return (code === "client_error" ? mediaRejectionReason(mediaReason, formatMessage) : null) ?? causeMessage(code, formatMessage)
}

/**
 * The user-facing reason a delivery failed, worded from its `failure_code`
 * (and, on `client_error`, its `media_reason`) — never the server's `error`
 * text. Null when there is no known
 * code (a row failed before codes existed): the caller shows its own fallback.
 */
export function publishFailureMessage(
  task: Pick<PublishTaskStatus, "is_auth_error" | "failure_code" | "media_reason" | "published_part_count" | "part_count">,
  formatMessage: FormatMessage,
): string | null {
  const cause = task.is_auth_error
    ? causeMessage("auth", formatMessage)
    : failureCause(task.failure_code, task.media_reason, formatMessage)
  if (!cause) return null
  const published = task.published_part_count ?? 0
  const total = task.part_count ?? 0
  if (published <= 0 || total <= 1) return cause
  return `${cause} ${formatMessage(
    { id: "publish_failures.parts_published", defaultMessage: "{published} of {total} parts were published." },
    { published, total },
  )}`
}

/**
 * A published delivery that still carries a `failureCode` stopped part-way:
 * its first parts are live and the code says why the rest was not sent
 * (`back/app/tasks/publisher/chain.py` `stop_chain`), or its post is whole and a
 * comment added to it later failed (`added_comment.shown_code`). The line that says so,
 * or null for any other row.
 */
export function stoppedPartwayMessage(
  row: { status: string; failureCode?: string | null; publishedPartCount?: number | null },
  formatMessage: FormatMessage,
): string | null {
  if (row.status !== "published" || !row.failureCode) return null
  if (row.failureCode === "comment_not_sent") {
    return formatMessage({ id: "schedule_row.comment_not_sent", defaultMessage: "The comment wasn't sent." })
  }
  const count = row.publishedPartCount ?? 0
  return row.failureCode === "ai_app_not_authorized" || row.failureCode === "ai_app_revoked"
    ? formatMessage(
        {
          id: "schedule_row.stopped_partway.ai_app",
          defaultMessage:
            "Stopped after {count, plural, one {# part} other {# parts}}: the AI agent that sent it may no longer publish.",
        },
        { count },
      )
    : formatMessage(
        { id: "schedule_row.stopped_partway", defaultMessage: "Stopped after {count, plural, one {# part} other {# parts}}." },
        { count },
      )
}

/**
 * The reason a scheduled delivery failed, from the row's `failureCode` (and,
 * on `client_error`, its `mediaReason`) — the
 * planner never sees the server's `last_error` (signal 7fbed5). A row with no
 * known code (failed before codes existed) reads the generic line. Thread
 * progress is the caller's: the planner shows it as its own chip.
 */
export function scheduledFailureMessage(
  failureCode: string | null | undefined,
  mediaReason: string | null | undefined,
  formatMessage: FormatMessage,
): string {
  return (
    failureCause(failureCode, mediaReason, formatMessage) ??
    formatMessage({ id: "schedule_row.publish_failed", defaultMessage: "Publishing failed. Try publishing again." })
  )
}
