import { postCharHardLimit } from "@/types/post"
import { postLength } from "@/lib/postLength"
import type { SessionPost, SessionPostPublishSnapshot } from "@/types/session"

/** Compare the confirmed card with the fresh persisted target before dispatch. */
export function resolveStudioPublishTarget(
  post: SessionPost,
  connectionId: string,
  platform: string,
  expected: SessionPostPublishSnapshot,
  /** The target account's per-post limit (a free X account: 280); else the platform's. */
  limit: number = postCharHardLimit(platform),
) {
  const settings = post.perConnectionSettings?.[connectionId]
  const parts = settings?.partsOverride ?? (post.isThread ? post.parts : null)
  const text = parts?.[0] ?? settings?.contentOverride ?? post.post
  const needsReview = text !== expected.text
    || JSON.stringify(parts ?? null) !== JSON.stringify(expected.parts)
    || (parts?.length ? parts : [text]).some((part) => postLength(platform, part) > limit)
  return { text, parts, needsReview }
}
