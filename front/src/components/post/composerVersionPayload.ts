import { isSendableVariantId, scopeForVariantPayload } from "@/components/post/composerVariantScope"
import type { PartInput } from "@/types/post"

/** What the server holds of an account's own version (a post's or a Studio card's settings). */
type StoredVersion = { contentOverride?: unknown; partsOverride?: unknown } | null | undefined

/**
 * Each account's own version as a save writes it — the one rule of the post
 * writer and the Studio writer.
 *
 * - Every live account's version the composer holds is sent.
 * - A version the server holds and the composer dropped is cleared (`null`).
 * - A text version over a stored parts version is sent as ONE part: the server
 *   merges texts first and parts after, so a parts clear beside a new text
 *   dropped the new text and the account got the shared copy.
 *
 * `stored` is what the server holds now — the last successful write of this
 * opening, else the post as it opened — so a version written by an earlier
 * save that a later step failed after is still cleared.
 */
export function versionPayload({ contentOverrides, partsOverrides, stored, connectors }: {
  contentOverrides: Record<string, string>
  partsOverrides: Record<string, PartInput[]>
  stored: Record<string, StoredVersion> | null | undefined
  connectors: readonly { id: string }[]
}): {
  connectionContentOverrides: Record<string, string | null>
  connectionPartsOverrides: Record<string, Array<{ content: string }> | null>
} {
  const connectionContentOverrides: Record<string, string | null> = {
    ...scopeForVariantPayload(contentOverrides, connectors),
  }
  const connectionPartsOverrides: Record<string, Array<{ content: string }> | null> = Object.fromEntries(
    Object.entries(scopeForVariantPayload(partsOverrides, connectors)).map(([id, parts]) => [
      id,
      parts.map((part) => ({ content: part.content })),
    ]),
  )
  for (const [id, settings] of Object.entries(stored ?? {})) {
    // A clear names the account, and the server checks every account named:
    // never one no longer connected (the whole save would 400).
    if (!isSendableVariantId(id, connectors)) continue
    if (settings?.partsOverride && partsOverrides[id] === undefined) {
      const text = connectionContentOverrides[id]
      // A blank text (an own empty Instagram/Facebook caption) stays a text beside
      // the parts clear: the server keeps a blank caption through that clear.
      if (typeof text === "string" && text.trim()) {
        connectionPartsOverrides[id] = [{ content: text }]
        delete connectionContentOverrides[id]
      } else {
        connectionPartsOverrides[id] = null
      }
    }
    if (typeof settings?.contentOverride === "string" && contentOverrides[id] === undefined && !(id in connectionContentOverrides)) {
      connectionContentOverrides[id] = null
    }
  }
  return { connectionContentOverrides, connectionPartsOverrides }
}
