const MAX_LENGTH = 50
const INVALID_TOPIC_CHARS = /[.&]/g

/** A Threads topic as Threads takes it: no "." or "&", at most 50 characters. */
export function sanitizeTopic(raw: string): string {
  return raw.replace(INVALID_TOPIC_CHARS, "").slice(0, MAX_LENGTH)
}

/**
 * Extract community ID from a URL or raw ID.
 * Accepts: "1234567890" or "https://x.com/i/communities/1234567890"
 */
export function extractCommunityId(raw: string): string {
  const trimmed = raw.trim()
  const match = trimmed.match(/communities\/(\d+)/)
  if (match) return match[1]
  if (/^\d+$/.test(trimmed)) return trimmed
  return trimmed.slice(0, MAX_LENGTH)
}
