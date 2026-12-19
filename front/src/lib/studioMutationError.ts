import type { IntlShape } from "react-intl"
import { ApiError } from "@/services/api"

export function isRetryableStudioMutation(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 409 || error.status === 503)
}

/** The 409 `post_changed` of a save edited from an older copy (another tab, an
 *  AI app or the API saved the post since). */
export function postChangedText(formatMessage: IntlShape["formatMessage"]): string {
  return formatMessage({
    id: "composer.toast.post_changed_elsewhere",
    defaultMessage: "This post was changed in another tab or app. Your text is still here — reload to see the newer version.",
  })
}

/**
 * Keep the retry instruction visible without exposing an API route in a toast.
 *
 * The case is the refusal's machine `code` (`back/app/services/coded_http_error.py`),
 * never the words of its `detail`; each code's text is a catalogue line.
 */
export function studioMutationError(
  error: unknown,
  fallback: string,
  formatMessage: IntlShape["formatMessage"],
  pendingDeliveryMessage?: string,
  publishingMessage?: string,
): string {
  if (!(error instanceof ApiError)) return fallback
  switch (error.code) {
    case "generation_in_progress":
      return formatMessage({
        id: "post_studio.error.generation_in_progress",
        defaultMessage: "Generation in progress. Try again when it finishes.",
      })
    case "save_unavailable":
      return formatMessage({
        id: "post_studio.error.save_unavailable",
        defaultMessage: "Couldn't save right now. Try again.",
      })
    case "pending_delivery":
      return pendingDeliveryMessage ?? formatMessage({
        id: "post_studio.error.pending_delivery",
        defaultMessage: "This post has a pending delivery. Cancel it in Calendar, then try deleting again.",
      })
    case "delivery_publishing":
      // A delivery out right now: nothing to cancel, the act waits it out.
      return publishingMessage ?? formatMessage({
        id: "api_error.delivery_publishing",
        defaultMessage: "A delivery is publishing right now. Wait for it to finish, then try again.",
      })
    case "post_not_selectable":
      return formatMessage({
        id: "post_studio.error.post_not_selectable",
        defaultMessage: "This post is no longer in this chat. Restore it from Post history to select it.",
      })
    case "saved_draft_gone":
      return formatMessage({
        id: "post_studio.error.saved_draft_gone",
        defaultMessage: "This post's draft was deleted or already published, so it can't be saved again.",
      })
    case "post_changed":
      return postChangedText(formatMessage)
    case "post_publishing":
      return formatMessage({
        id: "post_studio.error.post_publishing",
        defaultMessage: "This post is still being published. Delete it once that finishes.",
      })
    default:
      return fallback
  }
}
