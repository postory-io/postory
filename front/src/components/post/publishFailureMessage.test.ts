/**
 * The mapper renders nothing itself, so its ids are proven here: every code the
 * backend writes is worded, and every id it can emit resolves in the catalogue.
 */
import { describe, expect, it } from "vitest"
import { createIntl } from "react-intl"

import en from "@/locales/en.json"

import {
  mediaRejectionReason,
  needsReconnect,
  publishFailureMessage,
  scheduledFailureMessage,
  stoppedPartwayMessage,
} from "./publishFailureMessage"

// The closed vocabulary of back/app/services/publish_failure_codes.py (FAILURE_CODES).
const CODES = [
  "auth", "x_reauth_required", "reply_permission", "account_restricted",
  "connection_missing", "client_error", "rate_limited", "retries_exhausted",
  "internal_error", "reaped", "dispatch_failed", "ai_app_not_authorized",
  "ai_app_revoked", "reply_paced", "credits_exhausted", "channel_paused", "unsupported_platform",
  "media_unavailable", "outcome_unconfirmed",
  "cloud_unreachable", "cloud_key_stopped", "cloud_plan_needed", "cloud_too_late", "cloud_refused",
]

// back/app/services/publish_failure_codes.py MEDIA_REASONS.
const MEDIA_REASONS = [
  "threads_video_too_long", "threads_video_format", "threads_audio_format",
  "threads_video_download", "threads_aspect_ratio", "threads_bit_rate",
  "threads_frame_rate",
  "tiktok_posting_limit", "tiktok_account_banned", "tiktok_privacy_changed",
  "tiktok_private_account_required", "tiktok_media_format", "tiktok_media_download",
  "tiktok_spam_text", "tiktok_app_update", "tiktok_cancelled",
  "tiktok_frame_rate", "tiktok_duration", "tiktok_photo_size", "tiktok_file_format",
  "pinterest_trial_access", "pinterest_sandbox_board",
  "youtube_no_channel", "youtube_long_video", "youtube_upload_limit", "youtube_upload_unconfirmed",
  "youtube_rejected", "youtube_processing_failed",
  "snapchat_link", "snapchat_link_vertical", "snapchat_media", "snapchat_rejected",
  "instagram_trial_followers",
]

describe("publishFailureMessage", () => {
  it("words every failure code from the catalogue", () => {
    const missing: string[] = []
    const intl = createIntl({
      locale: "en",
      messages: en as Record<string, string>,
      onError: (err) => missing.push(String(err)),
    })
    for (const code of CODES) {
      const text = publishFailureMessage(
        { failure_code: code, published_part_count: 2, part_count: 3 },
        intl.formatMessage,
      )
      expect(text, code).toBeTruthy()
    }
    expect(missing).toEqual([])
  })

  it("returns null without a known code, so the caller keeps its fallback", () => {
    const intl = createIntl({ locale: "en", messages: en as Record<string, string> })
    expect(publishFailureMessage({ failure_code: null }, intl.formatMessage)).toBeNull()
    expect(publishFailureMessage({ failure_code: "something_new" }, intl.formatMessage)).toBeNull()
  })

  it("adds the part count only to a thread that partly went out", () => {
    const intl = createIntl({ locale: "en", messages: en as Record<string, string> })
    const f = intl.formatMessage
    expect(publishFailureMessage({ failure_code: "rate_limited", published_part_count: 0, part_count: 3 }, f))
      .toBe("The platform's posting limit was reached. Wait a while, then retry.")
    expect(publishFailureMessage({ failure_code: "rate_limited", published_part_count: 2, part_count: 3 }, f))
      .toBe("The platform's posting limit was reached. Wait a while, then retry. 2 of 3 parts were published.")
  })

  it("offers reconnect for the account's codes and the connection's own state", () => {
    expect(needsReconnect({ failure_code: "auth" })).toBe(true)
    expect(needsReconnect({ failure_code: "reply_permission" })).toBe(true)
    expect(needsReconnect({ failure_code: "retries_exhausted" })).toBe(false)
    expect(needsReconnect({ failure_code: null, is_auth_error: true })).toBe(true)
  })

  it("words a scheduled row from its code, and never returns server text", () => {
    const en_ = createIntl({ locale: "en", messages: en as Record<string, string> }).formatMessage
    expect(scheduledFailureMessage("retries_exhausted", null, en_))
      .toBe("The platform didn't respond after several tries. Retry in a few minutes.")
    expect(scheduledFailureMessage(null, null, en_)).toBe("Publishing failed. Try publishing again.")
    expect(scheduledFailureMessage("something_new", null, en_)).toBe("Publishing failed. Try publishing again.")
  })

  it("words a client_error's media reason in the dialog and the planner, else the generic line", () => {
    const en_ = createIntl({ locale: "en", messages: en as Record<string, string> }).formatMessage
    const tooLong = "Threads rejected the video: it is longer than Threads allows (5 minutes max)."
    const generic = "The platform rejected this post. Check its text and media, then retry."
    expect(publishFailureMessage({ failure_code: "client_error", media_reason: "threads_video_too_long" }, en_))
      .toBe(tooLong)
    expect(scheduledFailureMessage("client_error", "threads_video_too_long", en_)).toBe(tooLong)
    // Unknown or absent reason: today's generic line.
    expect(scheduledFailureMessage("client_error", null, en_)).toBe(generic)
    expect(scheduledFailureMessage("client_error", "something_new", en_)).toBe(generic)
    expect(publishFailureMessage({ failure_code: "client_error", media_reason: null }, en_)).toBe(generic)
    // A reason only words a client_error.
    expect(scheduledFailureMessage("retries_exhausted", "threads_video_too_long", en_))
      .toBe("The platform didn't respond after several tries. Retry in a few minutes.")
  })

  it("words each TikTok media check by its own reason, and a stored tiktok_media_format row still reads", () => {
    const en_ = createIntl({ locale: "en", messages: en as Record<string, string> }).formatMessage
    expect(scheduledFailureMessage("client_error", "tiktok_frame_rate", en_))
      .toBe("TikTok rejected the video's frame rate. TikTok needs 23–60 fps.")
    expect(mediaRejectionReason("tiktok_duration", en_)).toContain("up to 10 minutes")
    expect(mediaRejectionReason("tiktok_photo_size", en_)).toContain("20 MB and at most 1080p")
    expect(mediaRejectionReason("tiktok_file_format", en_)).toContain("MP4, MOV or WebM")
    expect(mediaRejectionReason("tiktok_media_format", en_)).toContain("TikTok rejected the media.")
  })

  it("words every media reason from the catalogue", () => {
    const missing: string[] = []
    const intl = createIntl({
      locale: "en",
      messages: en as Record<string, string>,
      onError: (err) => missing.push(String(err)),
    })
    for (const reason of MEDIA_REASONS) {
      expect(mediaRejectionReason(reason, intl.formatMessage), reason).toBeTruthy()
    }
    expect(missing).toEqual([])
  })
})

describe("stoppedPartwayMessage", () => {
  const formatFor = (messages: Record<string, string>, locale: string) =>
    createIntl({ locale, messages, onError: () => { throw new Error("missing message") } }).formatMessage

  it("says a published row with a code stopped part-way, by the code", () => {
    const en_ = formatFor(en, "en")
    const row = { status: "published", failureCode: "ai_app_not_authorized", publishedPartCount: 1 }
    expect(stoppedPartwayMessage(row, en_)).toBe(
      "Stopped after 1 part: the AI agent that sent it may no longer publish.",
    )
    expect(stoppedPartwayMessage({ ...row, failureCode: "rate_limited", publishedPartCount: 2 }, en_)).toBe(
      "Stopped after 2 parts.",
    )
  })

  it("is null for a whole delivery and for any row that is not published", () => {
    const fmt = formatFor(en, "en")
    expect(stoppedPartwayMessage({ status: "published", failureCode: "comment_not_sent", publishedPartCount: 1 }, fmt)).toBe("The comment wasn't sent.")
    expect(stoppedPartwayMessage({ status: "published", failureCode: null, publishedPartCount: 3 }, fmt)).toBeNull()
    expect(stoppedPartwayMessage({ status: "failed", failureCode: "auth", publishedPartCount: 1 }, fmt)).toBeNull()
  })
})
