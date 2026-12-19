import { safeSessionStorage } from "@/lib/safeStorage"

/**
 * A chat composer's typed, unsent message, kept across a reload:
 * this tab only (sessionStorage), one key per user and composer — Home, or a
 * chat by its session id. Written debounced (`flushUnsent` writes what waits);
 * a sign-out or another account in this tab removes it. Kept whole, never cut:
 * the composer holds text past its send limit too (`chatMessageLimit`).
 */
const PREFIX = "postory.unsent."
export const UNSENT_WRITE_MS = 300

const waiting = new Map<string, { text: string; timer: ReturnType<typeof setTimeout> }>()

const userPrefix = (userId: string) => `${PREFIX}${userId}.`

/** Home's or a chat's key for this user; null while there is no user. */
export function unsentKey(userId: string | null | undefined, composer: "home" | { sessionId: string }): string | null {
  if (!userId) return null
  return userPrefix(userId) + (composer === "home" ? "home" : "chat." + composer.sessionId)
}

export function readUnsent(key: string): string | null {
  const text = waiting.get(key)?.text ?? safeSessionStorage.getItem(key)
  return text?.trim() ? text : null
}

function cancel(key: string): void {
  clearTimeout(waiting.get(key)?.timer)
  waiting.delete(key)
}

/** Writes what waits for `key` now (the page is going away). */
export function flushUnsent(key: string): void {
  const text = waiting.get(key)?.text
  if (text === undefined) return
  cancel(key)
  // A write that did not land leaves no older text behind.
  if (!safeSessionStorage.setItemChecked(key, text)) safeSessionStorage.removeItem(key)
}

export function writeUnsent(key: string, text: string): void {
  cancel(key)
  waiting.set(key, { text, timer: setTimeout(() => flushUnsent(key), UNSENT_WRITE_MS) })
}

export function clearUnsent(key: string): void {
  cancel(key)
  safeSessionStorage.removeItem(key)
}

/** Every composer's text in this tab but `userId`'s (null: all of it, a sign-out), waiting writes too. */
export function dropUnsentExcept(userId: string | null): void {
  const keep = userId ? userPrefix(userId) : null
  for (const key of [...waiting.keys(), ...safeSessionStorage.keys()]) {
    if (key.startsWith(PREFIX) && !(keep && key.startsWith(keep))) clearUnsent(key)
  }
}
