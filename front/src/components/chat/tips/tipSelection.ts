/**
 * Which tip, if any, a chat shows next. Pure: no React, no storage, no network —
 * `useTipEngine` owns those and hands the context in through a loader that is
 * only called once a tip is actually being picked.
 */
import {
  TIPS,
  GLOBAL_COOLDOWN_HOURS,
  SHOW_PROBABILITY,
  type TipContext,
  type TipDefinition,
  type TipSurface,
} from "./tipDefinitions"

export interface TipTrackEntry {
  showCount: number
  lastShownAt: number
}

/** The `postory:tips-tracker` localStorage entry. */
export interface TipTrackerData {
  lastShownAt: number
  tips: Record<string, TipTrackEntry>
}

/** Per-chat state; lives in a ref in `useTipEngine`. */
export interface ChatTipState {
  tipsShown: number
  guaranteedDone: boolean
  lastShownTip: boolean
}

export const MAX_TIPS_PER_CHAT = 2

export function hoursToMs(hours: number): number {
  return hours * 60 * 60 * 1000
}

export function isOnSurface(tip: TipDefinition, surface: TipSurface): boolean {
  return !tip.surfaces || tip.surfaces.includes(surface)
}

/** Tips under their show cap, out of their own cooldown, on this surface, whose condition holds. */
export async function filterEligible(
  tips: TipDefinition[],
  ctx: TipContext,
  tracker: TipTrackerData,
  now: number,
): Promise<TipDefinition[]> {
  const eligible: TipDefinition[] = []
  for (const tip of tips) {
    const track = tracker.tips[tip.id]

    if (track && track.showCount >= tip.maxShows) continue
    if (track && now - track.lastShownAt < hoursToMs(tip.cooldownHours)) continue
    if (!isOnSurface(tip, ctx.surface)) continue

    if (tip.condition) {
      try {
        const passes = await tip.condition(ctx)
        if (!passes) continue
      } catch {
        continue
      }
    }

    eligible.push(tip)
  }
  return eligible
}

/** A random tip among those shown the fewest times. */
export function pickLeastShown(
  tips: TipDefinition[],
  tracker: TipTrackerData,
  random: () => number = Math.random,
): TipDefinition {
  const minCount = Math.min(...tips.map((t) => tracker.tips[t.id]?.showCount ?? 0))
  const leastShown = tips.filter((t) => (tracker.tips[t.id]?.showCount ?? 0) === minCount)
  return leastShown[Math.floor(random() * leastShown.length)]
}

export interface SelectTipOptions {
  now?: number
  random?: () => number
  tips?: TipDefinition[]
}

/**
 * `surface` is known up front (it filters the guaranteed candidates before any
 * fetch); `loadContext` builds the rest and is called at most once, and only
 * when a guaranteed candidate exists or the cooldown and the roll let a tip through.
 */
export async function selectTip(
  surface: TipSurface,
  loadContext: () => Promise<TipContext>,
  tracker: TipTrackerData,
  chatState: ChatTipState,
  { now = Date.now(), random = Math.random, tips = TIPS }: SelectTipOptions = {},
): Promise<TipDefinition | null> {
  if (chatState.tipsShown >= MAX_TIPS_PER_CHAT) return null

  let ctx: TipContext | null = null
  const context = async () => (ctx ??= await loadContext())

  // Guaranteed tips: one per chat, skipping the global cooldown and the roll. The
  // first eligible one in declaration order wins, so they arrive in order.
  if (!chatState.guaranteedDone) {
    const unseen = tips.filter(
      (t) => t.guaranteed && !tracker.tips[t.id]?.showCount && isOnSurface(t, surface),
    )
    if (unseen.length > 0) {
      const eligible = await filterEligible(unseen, await context(), tracker, now)
      if (eligible.length > 0) return eligible[0]
    }
  }

  if (now - tracker.lastShownAt < hoursToMs(GLOBAL_COOLDOWN_HOURS)) return null
  if (random() >= SHOW_PROBABILITY) return null

  const eligible = await filterEligible(tips, await context(), tracker, now)
  if (eligible.length === 0) return null

  return pickLeastShown(eligible, tracker, random)
}

/** The tracker after `tip` was shown at `now`. */
export function recordShown(
  tracker: TipTrackerData,
  tip: TipDefinition,
  now: number,
): TipTrackerData {
  const prev = tracker.tips[tip.id]
  return {
    ...tracker,
    lastShownAt: now,
    tips: {
      ...tracker.tips,
      [tip.id]: { showCount: (prev?.showCount ?? 0) + 1, lastShownAt: now },
    },
  }
}
