import type { Post } from "@/types/post"

/**
 * The accounts one draft is for. An AI app can make ONE draft for
 * several accounts: the post's primary `socialConnectionId` plus every account
 * whose `perConnectionSettings[id].target === true`.
 *
 * Returns the live ones, primary first, only when they are two or more — a
 * draft for one account (or a post with no markers at all) returns `[]`, so
 * every caller keeps its single-account behaviour for it unchanged.
 */
export function draftTargetConnectionIds(
  post: Pick<Post, "socialConnectionId" | "perConnectionSettings">,
  connectors: readonly { id: string }[],
): string[] {
  const marked = Object.entries(post.perConnectionSettings ?? {})
    .filter(([, settings]) => settings?.target === true)
    .map(([id]) => id)
  if (marked.length === 0) return []
  const liveIds = new Set(connectors.map((connector) => connector.id))
  const ids = Array.from(new Set([
    ...(post.socialConnectionId ? [post.socialConnectionId] : []),
    ...marked,
  ])).filter((id) => liveIds.has(id))
  return ids.length > 1 ? ids : []
}
