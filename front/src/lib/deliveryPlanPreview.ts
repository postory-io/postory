import type { PostMedia } from "@/types/post"
import type { PublishPrefs } from "@/services/publishPrefs"
import { hasFirstComment, networkCapability, threadMode } from "@/lib/networkLimits"

/**
 * Whether `platform` chains replies — only there a finisher or first comment goes
 * out (`post_plan._CHAIN_PLATFORMS`): its network's `first_comment` in the catalog.
 */
export function chainsReplies(platform: string | null | undefined): boolean {
  return hasFirstComment(platform)
}

export interface PlanPreviewPart {
  content: string
  media: PostMedia[]
  delaySeconds: number | null
  kind: "thread" | "finisher" | "comment"
}

export interface PlanPreviewInput {
  platform: string | null | undefined
  /** The account's thread parts (its version or the shared one), delays by position. */
  parts: Array<{ content: string; media: PostMedia[]; delaySeconds?: number | null }>
  isGhost: boolean
  /** The post answers a received reply (`Post.replyTo`): it sends its own parts only. */
  isReply?: boolean
  /** The account's finisher, when loaded. */
  prefs?: PublishPrefs | null
  /** The post's first comment and its wait. */
  firstComment: string
  firstCommentDelaySeconds: number | null
  /** The account's own comment; "" = none there; undefined = the post's. */
  commentOverride?: string
}

/**
 * What one delivery sends, in order — the front mirror of
 * `services/post_plan.effective_delivery_plan` for the composer's unsaved
 * state: the thread parts, then on a reply-chain network (not a ghost, not a
 * reply to a received reply) the finisher when the thread is long enough,
 * then the first comment.
 */
export function previewDeliveryPlan(input: PlanPreviewInput): PlanPreviewPart[] {
  const parts: PlanPreviewPart[] = input.parts.map((part, index) => ({
    content: part.content,
    media: part.media,
    delaySeconds: index > 0 ? part.delaySeconds ?? null : null,
    kind: "thread",
  }))
  if (input.isGhost) return parts.slice(0, 1)
  return [...parts, ...deliveryExtras(input, parts.length)]
}

/** The operations added to the account's own version, in server delivery order. */
export function deliveryExtras(input: Omit<PlanPreviewInput, "parts">, partCount: number): PlanPreviewPart[] {
  const extras: PlanPreviewPart[] = []
  if (input.isGhost || input.isReply || threadMode(input.platform) === "none") return extras
  const prefs = input.prefs
  const finisher = (prefs?.finisher_text ?? "").trim()
  if (networkCapability(input.platform, "finisher") === "available" && prefs?.finisher_enabled && finisher && partCount >= Math.max(1, prefs.finisher_min_parts || 1)) {
    extras.push({ content: finisher, media: [], delaySeconds: prefs.finisher_delay_seconds, kind: "finisher" })
  }
  const comment = (input.commentOverride !== undefined ? input.commentOverride : input.firstComment).trim()
  if (hasFirstComment(input.platform) && comment) {
    extras.push({ content: comment, media: [], delaySeconds: input.firstCommentDelaySeconds, kind: "comment" })
  }
  return extras
}
