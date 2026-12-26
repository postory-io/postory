import { defineMessages, type IntlShape } from "react-intl"

import { capabilityReason } from "@/lib/capabilities"
import type { PlatformDelivery } from "@/services/platformDeletions"

/** Why a live post takes no comment on one account, by the server's code (`live_comment.REASONS`). */
const REASONS = defineMessages({
  sending: { id: "posts.add_comment.still_publishing", defaultMessage: "Still publishing" },
  deleted: { id: "posts.platform_delete.note_deleted", defaultMessage: "Already deleted" },
  disconnected: { id: "posts.add_comment.why_disconnected", defaultMessage: "This channel is no longer connected" },
  not_live: { id: "posts.add_comment.why_not_live", defaultMessage: "Didn't go out completely. Retry it first." },
  ghost: { id: "posts.add_comment.why_ghost", defaultMessage: "Can't comment on a ghost post" },
  reply: { id: "posts.add_comment.why_reply", defaultMessage: "This post is itself a reply" },
  story: { id: "posts.add_comment.why_story", defaultMessage: "Can't comment on a story" },
  on_cloud: { id: "posts.add_comment.why_on_cloud", defaultMessage: "Connected on Postory Cloud. Add the comment there." },
  paused: { id: "posts.add_comment.why_paused", defaultMessage: "This channel is paused" },
  reconnect_required: { id: "schedule_row.hold.reconnect", defaultMessage: "Needs reconnect" },
  too_many_parts: { id: "posts.add_comment.why_too_many_parts", defaultMessage: "It already has the most parts a post can have" },
})

/** The line under an account that cannot take a comment; the network's own "no" in the copy table's words. */
export function commentRefusalText(
  intl: IntlShape, code: string | null | undefined, delivery: Pick<PlatformDelivery, "platform" | "comment_capability">,
): string | null {
  if (code && Object.hasOwn(REASONS, code)) return intl.formatMessage(REASONS[code as keyof typeof REASONS])
  return capabilityReason("first_comment", delivery.comment_capability ?? null, delivery.platform, intl.locale)
}
