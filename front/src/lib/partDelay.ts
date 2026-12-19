/**
 * A wait between a thread's parts (and before a first comment): null = straight
 * after, else 1 min .. 2 h — the range the backend stores
 * (`schemas/post.py` `normalize_delay_seconds`, the DB CHECK 60..7200).
 */
export const MIN_PART_DELAY_SECONDS = 60
export const MAX_PART_DELAY_SECONDS = 7200

/** The presets the "+ wait" menu offers, in seconds. */
export const PART_DELAY_PRESETS = [60, 300, 900, 3600] as const

/** Minutes typed into "custom" → seconds within range, or null when not a valid wait. */
export function delayFromMinutes(raw: string): number | null {
  const minutes = Number(raw.trim())
  if (!Number.isFinite(minutes) || !Number.isInteger(minutes)) return null
  const seconds = minutes * 60
  if (seconds < MIN_PART_DELAY_SECONDS || seconds > MAX_PART_DELAY_SECONDS) return null
  return seconds
}

/** A delay split for display: whole hours and the minutes left over. */
export function delayParts(seconds: number): { hours: number; minutes: number } {
  const totalMinutes = Math.round(seconds / 60)
  return { hours: Math.floor(totalMinutes / 60), minutes: totalMinutes % 60 }
}
