/**
 * Posting slots turned off per channel: a channel with
 * `slots_enabled: false` has no queue. A post offers Queue / "Add to queue" /
 * "Next free slot" only when EVERY channel it targets has slots on; otherwise
 * only Schedule (pick a time) and Publish now. A channel the list does not carry
 * the flag for reads as on (the server's default).
 */
export interface SlotsFlag {
  id: string
  slots_enabled?: boolean | null
}

/** The channels among `ids` whose posting slots are off. */
export function slotsOffAmong<T extends SlotsFlag>(ids: Iterable<string>, connectors: readonly T[]): T[] {
  const wanted = new Set(ids)
  return connectors.filter((connector) => wanted.has(connector.id) && connector.slots_enabled === false)
}

/** Whether a post on `ids` may be queued: none of them has its slots off. */
export function queueOffered(ids: Iterable<string>, connectors: readonly SlotsFlag[]): boolean {
  return slotsOffAmong(ids, connectors).length === 0
}

/** Whether the user has at least one channel with posting slots on. */
export function anySlotsOn(connectors: readonly SlotsFlag[]): boolean {
  return connectors.some((connector) => connector.slots_enabled !== false)
}
