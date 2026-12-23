import { threadMode } from "@/lib/networkLimits"

/**
 * Whether a network posts one part (its catalog `thread_mode` is `none`: LinkedIn,
 * YouTube, TikTok…); false while the catalog is not loaded, so nothing is dropped
 * before it is known.
 */
export function postsOnePart(platform: string | null | undefined): boolean {
  return threadMode(platform) === "none"
}

/**
 * A chat post's shared text as its parts: a thread's list, else its one text. A one-entry
 * list beside `post` is never read — an edit of the text leaves it old.
 */
export function sharedPartsOf(post: { post: string; parts?: string[] | null }): string[] {
  return post.parts && post.parts.length > 1 ? post.parts : [post.post]
}

/**
 * The parts one account really gets — the server's `effective_post_parts`, the one
 * resolver every screen reads: its own version (its parts, else its one text alone),
 * else the shared parts — part 1 alone on a network that posts one part (
 * where multi-part is available the post goes out in parts, where not, part 1).
 */
export function resolveAccountParts<T>(
  shared: T[],
  own: { parts?: T[] | null; text?: T | null },
  platform: string | null | undefined,
): T[] {
  if (own.parts && own.parts.length > 0) return own.parts
  if (own.text !== undefined && own.text !== null) return [own.text]
  return shared.length > 1 && postsOnePart(platform) ? shared.slice(0, 1) : shared
}

/** Of a post's accounts, the ones its shared text goes to: those with no version of their own. */
export function sharedTextTargets(
  accountIds: Iterable<string>,
  contentOverrides: Record<string, unknown>,
  partsOverrides: Record<string, unknown>,
): string[] {
  return [...accountIds].filter((id) => contentOverrides[id] === undefined && partsOverrides[id] === undefined)
}

/** Whether an account goes out with part 1 alone of the shared parts (no own version, a one-part network). */
export function takesPartOneOnly(sharedCount: number, hasOwnVersion: boolean, platform: string | null | undefined): boolean {
  return sharedCount > 1 && !hasOwnVersion && postsOnePart(platform)
}
