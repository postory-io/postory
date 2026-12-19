/**
 * Per-account text versions are keyed by social connection id, and that key
 * outlives the connection: disconnecting an account leaves its
 * `per_connection_settings` entry on every post it touched. The composer used
 * to hydrate and re-send those dead keys, and `update_post` rejects the whole
 * save with 400 "One or more variant accounts are unavailable" — the post can
 * no longer be saved, scheduled or published, and the error names no account.
 *
 * So: never carry a version for an id that is not a live connector.
 *
 * Two strictnesses, because the two directions fail differently:
 *  - **Hydration** (`scopeToLiveConnectors`) is lenient about an empty connector
 *    list. Empty usually means "not loaded yet", and dropping versions from
 *    composer state would show the user the Original as if their version were
 *    gone.
 *  - **Payloads** (`scopeForVariantPayload` / `isSendableVariantId`) are strict.
 *    A user who disconnected every account has an empty list for real, and a
 *    lenient filter there sends the dead ids and 400s the whole save — the draft
 *    can no longer be saved at all. Sending an empty map is safe: the server
 *    merges only the keys it is given, so nothing is wiped.
 */

function idSet(
  connectors: readonly { id: string }[] | ReadonlySet<string>,
): ReadonlySet<string> {
  return connectors instanceof Set
    ? connectors
    : new Set((connectors as readonly { id: string }[]).map((connector) => connector.id))
}

/**
 * Hydration filter. Drops every entry whose key is not a live connector, but
 * passes an empty connector list through untouched (see above).
 */
export function scopeToLiveConnectors<T>(
  entries: Record<string, T>,
  connectors: readonly { id: string }[] | ReadonlySet<string>,
): Record<string, T> {
  const liveIds = idSet(connectors)
  if (liveIds.size === 0) return { ...entries }
  return Object.fromEntries(
    Object.entries(entries).filter(([connectionId]) => liveIds.has(connectionId)),
  )
}

/**
 * Payload filter. Only ids the API will accept survive — including when the
 * user has no connected accounts at all, where the result is an empty map and
 * the save goes through instead of 400ing.
 */
export function scopeForVariantPayload<T>(
  entries: Record<string, T>,
  connectors: readonly { id: string }[] | ReadonlySet<string>,
): Record<string, T> {
  const liveIds = idSet(connectors)
  return Object.fromEntries(
    Object.entries(entries).filter(([connectionId]) => liveIds.has(connectionId)),
  )
}

/** True when this id may appear in a variant payload — the `null` clear included. */
export function isSendableVariantId(
  connectionId: string,
  connectors: readonly { id: string }[] | ReadonlySet<string>,
): boolean {
  return idSet(connectors).has(connectionId)
}
