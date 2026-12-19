import { safeLocalStorage } from "@/lib/safeStorage"

/**
 * Text the public site hands to Home across signup: a free tool's CTA stashes the
 * visitor's post, a site example's "Try this prompt" its prompt,
 * on click; Home (`useStartArrival`) puts it in the composer, never sent (no credit
 * without a click). Its `mode` says what it is for: `format`
 * (a free tool's post) picks the Fix & Format skill (`POST_FORMAT_SLUG`); `post`,
 * `image` and `video` (an example's prompt) go in as written — the agent decides
 * from the words, as for any message. localStorage, not sessionStorage: email signup verifies in
 * a new tab while the first stays open, so the stash outlives every tab that
 * shows it until a send from Home clears it. A day old, it is dropped unread.
 */
const KEY = "postory.homePrefill"
// The Formatter's key, before it went: a stash made just before
// the deploy is still taken once.
const OLD_KEY = "postory.formatterPrefill"
const MAX_AGE_MS = 24 * 60 * 60 * 1000
const MAX_CHARS = 25_000

/** The Fix & Format skill's slug (back/app/services/post_format.py POST_FORMAT_SLUG). */
export const POST_FORMAT_SLUG = "fix-format"

/** What the stashed text is for (see above). A stash without one is a free tool's: `format`. */
export type HomePrefillMode = "format" | "post" | "image" | "video"

const MODES: readonly HomePrefillMode[] = ["format", "post", "image", "video"]

export interface HomePrefill {
  text: string
  mode: HomePrefillMode
}

export function stashHomePrefill(text: string, mode: HomePrefillMode = "format"): void {
  const value = text.trim() ? text.slice(0, MAX_CHARS) : ""
  if (!value) {
    safeLocalStorage.removeItem(KEY)
    return
  }
  safeLocalStorage.setItem(KEY, JSON.stringify({ text: value, mode, at: Date.now() }))
}

function readKey(key: string, now: number): HomePrefill | null {
  const raw = safeLocalStorage.getItem(key)
  if (raw === null) return null
  let entry: HomePrefill | null = null
  try {
    const parsed: unknown = JSON.parse(raw)
    if (parsed && typeof parsed === "object") {
      const { text: value, at, mode } = parsed as { text?: unknown; at?: unknown; mode?: unknown }
      if (typeof value === "string" && typeof at === "number" && now - at <= MAX_AGE_MS) {
        const text = value.slice(0, MAX_CHARS)
        const known = MODES.find((m) => m === mode)
        entry = text ? { text, mode: known ?? "format" } : null
      }
    }
  } catch {
    entry = null
  }
  // Junk or a day old: gone for good.
  if (entry === null) safeLocalStorage.removeItem(key)
  return entry
}

/** The stash with its mode, left in storage; null when none or stale (a stale one is dropped). */
export function peekHomePrefillEntry(now: number = Date.now()): HomePrefill | null {
  return readKey(KEY, now) ?? readKey(OLD_KEY, now)
}

/** The stashed text alone, left in storage; null when none or stale. */
export function peekHomePrefill(now: number = Date.now()): string | null {
  return peekHomePrefillEntry(now)?.text ?? null
}

/** A send from Home: the stash has done its work (every tab's composer had it). */
export function clearHomePrefill(): void {
  safeLocalStorage.removeItem(KEY)
  safeLocalStorage.removeItem(OLD_KEY)
}
