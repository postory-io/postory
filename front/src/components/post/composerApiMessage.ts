/**
 * `ApiError.message` is prefixed for product analytics grouping ("PUT /api/... → 409: …"),
 * so putting it in a toast shows the user a request line instead of the reason.
 * `detail` is the sentence the backend wrote for them — a 409 from publish-now
 * or from a delivery-plan save is only useful if that sentence survives.
 */
import type { IntlShape } from "react-intl"
import { ApiError } from "@/services/api"
import { apiErrorMessage, isServerFailure, knownOrServerText } from "@/lib/apiErrorText"
import { postChangedText, studioMutationError } from "@/lib/studioMutationError"
import { capabilityReason, networkName } from "@/lib/capabilities"
import type { CapabilityState } from "@/types/connector"
import { atHandle } from "@/lib/platformNames"

/** A refusal's `handle` and `platform` fields as a sentence names the account (the catalog's prefix). */
function bodyHandle(handle: unknown, platform: unknown): string {
  return typeof handle === "string" && handle ? atHandle(handle, typeof platform === "string" ? platform : null) : ""
}

// Moved to lib/apiErrorText (Settings reads them too); re-exported for the composer's callers.
export { apiErrorMessage, isServerFailure }

/** The 409 `post_changed` of a save edited from an older copy (another tab, an
 *  AI app or the API saved the post since), or the plan's `delivery_changed`
 *  of a delivery re-timed from an older read (moved on the board meanwhile):
 *  the user's text stays where it is. */
export function isPostChangedElsewhere(err: unknown): boolean {
  return err instanceof ApiError && (err.code === "post_changed" || err.code === "delivery_changed")
}

export { postChangedText }

/**
 * A save that went through while what it owes the post's files after it did
 * not: a file the user took off is still on the post, or its new file order
 * is not. The composer stays open with the mark and the order
 * shown, and the next save tries again; no delivery step runs on it.
 */
export class MediaEditsNotSavedError extends Error {
  constructor(readonly step: "delete" | "reorder") {
    super(`post media ${step} after the save failed`)
    this.name = "MediaEditsNotSavedError"
  }
}

/**
 * An opened post's save whose text went through while a later step was refused:
 * the files' changes (`MediaEditsNotSavedError`) or the delivery plan. The post
 * holds the new text now; `reason` is the refusal.
 */
export class TextSavedError extends Error {
  constructor(readonly reason: unknown, readonly step: "files" | "schedule") {
    super(`post text saved, its ${step} step failed`)
    this.name = "TextSavedError"
  }
}

/** A 409 of a plan step after the text was saved: the deliveries moved elsewhere. */
export function scheduleChangedText(formatMessage: IntlShape["formatMessage"]): string {
  return formatMessage({
    id: "composer.toast.schedule_changed_elsewhere",
    defaultMessage: "This post's deliveries were changed in another tab or app. Reload to see them.",
  })
}

/** A broken server on a plan step after the text was saved. */
export function scheduleFailedRetryText(formatMessage: IntlShape["formatMessage"]): string {
  return formatMessage({
    id: "api_error.server",
    defaultMessage: "Something went wrong on our side. Try again in a minute.",
  })
}

function mediaEditsNotSavedText(err: unknown, formatMessage: IntlShape["formatMessage"]): string | null {
  if (!(err instanceof MediaEditsNotSavedError)) return null
  return err.step === "delete"
    ? formatMessage({ id: "composer.media.delete_failed", defaultMessage: "Failed to delete media" })
    : formatMessage({ id: "composer.media.reorder_failed", defaultMessage: "Failed to reorder media" })
}

/** A failed save's line when the server broke: the text is still in the editor. */
export function saveFailedKeepTextText(formatMessage: IntlShape["formatMessage"]): string {
  return formatMessage({
    id: "composer.toast.save_failed_keep_text",
    defaultMessage: "Couldn't save — your text is still here. Try again.",
  })
}

/** The 422 `first_comment_too_long` (`services/posts/comment.py`) from its
 *  fields: "The first comment for @handle is 320 / 300 characters". */
export function firstCommentTooLongText(err: unknown, formatMessage: IntlShape["formatMessage"]): string | null {
  if (!(err instanceof ApiError) || err.code !== "first_comment_too_long") return null
  const { handle, platform, limit, count } = err.body ?? {}
  if (typeof limit !== "number" || typeof count !== "number") return null
  return formatMessage(
    { id: "composer.toast.first_comment_too_long", defaultMessage: "The first comment for {handle} is {count} / {limit} characters. Shorten it to save." },
    { handle: bodyHandle(handle, platform), count, limit },
  )
}

/** The Auto-plug's refusals (`services/plugs/config.py`, `runs.save_plug`). */
export function autoPlugErrorText(err: unknown, formatMessage: IntlShape["formatMessage"]): string | null {
  if (!(err instanceof ApiError)) return null
  if (err.code === "auto_plug_reply_too_long") {
    const { handle, platform, limit, count } = err.body ?? {}
    if (typeof limit !== "number" || typeof count !== "number") return null
    return formatMessage(
      { id: "composer.toast.auto_plug_reply_too_long", defaultMessage: "The Auto-plug reply for {handle} is {count} / {limit} characters. Shorten it to save." },
      { handle: bodyHandle(handle, platform), count, limit },
    )
  }
  if (err.code === "auto_plug_no_action") {
    return formatMessage({ id: "composer.toast.auto_plug_no_action", defaultMessage: "An Auto-plug needs a reply, a repost or both." })
  }
  if (err.code === "auto_plug_settled") {
    return formatMessage({ id: "composer.toast.auto_plug_settled", defaultMessage: "This Auto-plug already ran, so it can't be changed." })
  }
  return null
}

/** The 422 `capability_unsupported` (`services/networks/capability_gate.py`)
 *  from its fields, in the copy table's words for the user's language:
 *  "LinkedIn doesn't allow a first comment". */
export function capabilityUnsupportedText(err: unknown, locale?: string): string | null {
  if (!(err instanceof ApiError) || err.code !== "capability_unsupported") return null
  const { network, capability, capability_state: state } = err.body ?? {}
  if (typeof network !== "string" || typeof capability !== "string" || typeof state !== "string") return null
  return capabilityReason(capability, state as CapabilityState, network, locale)
}

/** The 400 `multipart_unsupported` (`threads_util.multipart_http_error`):
 *  "LinkedIn posts one part: give it its own version". */
export function multipartUnsupportedText(err: unknown, formatMessage: IntlShape["formatMessage"]): string | null {
  if (!(err instanceof ApiError) || err.code !== "multipart_unsupported") return null
  const { network } = err.body ?? {}
  if (typeof network !== "string") return null
  return formatMessage(
    { id: "composer.validation.platform_no_multipart", defaultMessage: "{platform} posts one part: give it its own version" },
    { platform: networkName(network) },
  )
}

/** A composer write's failure as a toast line: `fallback` when the server
 *  broke, else the known codes in the user's language (`delivery_publishing`…),
 * else the server's sentence — it says what to do (re-attach
 *  a file), so an uncoded refusal is never a generic status line — else
 *  `fallback`. */
export function composerErrorText(
  err: unknown,
  fallback: string,
  formatMessage: IntlShape["formatMessage"],
  locale?: string,
): string {
  if (isServerFailure(err)) return fallback
  return mediaEditsNotSavedText(err, formatMessage)
    ?? (err instanceof ApiError && err.code === "media_swap_gone"
      ? formatMessage({ id: "backdrop.error.swap_gone", defaultMessage: "Couldn't save: an image on this post was changed or deleted elsewhere. Reload the post, or remove the image and add it again." })
      : null)
    ?? firstCommentTooLongText(err, formatMessage)
    ?? autoPlugErrorText(err, formatMessage)
    ?? capabilityUnsupportedText(err, locale)
    ?? multipartUnsupportedText(err, formatMessage)
    ?? studioMutationError(err, knownOrServerText(err, { locale: locale ?? "en", formatMessage }) ?? fallback, formatMessage)
}
