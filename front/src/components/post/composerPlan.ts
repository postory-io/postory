import type { AccountSchedule } from "@/components/post/accountSchedule"
import { isBulkRetimable } from "@/components/post/composerScheduleDiff"
import { isoToSchedule } from "@/components/post/composerScheduleSeed"
import { draftTargetConnectionIds } from "@/components/post/draftTargets"
import { hydrateScheduleRows } from "@/components/post/scheduleComposerState"
import type { Post } from "@/types/post"
import type { ScheduledPost, ScheduledPostMode } from "@/types/scheduled-post"

/**
 * An opened post's delivery plan, from what the server says and what the user
 * changed in this opening — one function for the first read and every later one.
 *
 * Two things are kept apart: the post's accounts (its membership, saved on the
 * post: its primary and every account marked for it) and its deliveries (the
 * rows). A delivery removed elsewhere takes only itself away — the account
 * stays the post's, with its own copy, unplanned until the user ticks it again;
 * a cancelled or skipped row is history, its channel ticked only while the post
 * still names it; an account the post went to directly stays held all opening.
 *
 * The server's plan comes from the post, its delivery rows and the accounts,
 * and only once all three are known: a post shown before its rows (the posts
 * list reads them after the posts) or its accounts must not plan anything yet,
 * or an account it already went to would be planned again.
 *
 * What the user changed is read as the difference between the composer's state
 * and the last server plan (`base`): a channel ticked or unticked, a row's time,
 * the footer's time, the per-channel switch, the mode. Those stay the user's on
 * every later read; everything else follows the server — a row's new time or
 * mode set in another tab, a new row, a row gone.
 */

export const UNRESOLVED = "unresolved" as const
export type Unresolved = typeof UNRESOLVED

export interface PlanSource {
  post: Pick<Post, "socialConnectionId" | "perConnectionSettings" | "deliveredConnectionIds" | "publishingConnectionIds">
  rows: readonly ScheduledPost[] | Unresolved
  connectors: readonly { id: string }[] | Unresolved
  /** A one-account post opened on another account (a Studio card's review of B). */
  activeConnectionId?: string | null
  /** The footer's time when no planned row gives one. */
  openTime: AccountSchedule
}

/** The part of the composer's state a plan sets and the user can change. */
export interface PlanState {
  selected: ReadonlySet<string>
  schedules: Readonly<Record<string, AccountSchedule>>
  deliveryTime: AccountSchedule
  perChannelTimes: boolean
  scheduleMode: ScheduledPostMode
  /** The rows keep their own modes (they differ and the user has not picked one). */
  mixedModes: boolean
}

export interface Plan extends PlanState {
  rows: Record<string, ScheduledPost>
  conflictingRows: ScheduledPost[]
  /**
   * Accounts the post went to, or is going to, directly (a Publish now, no row
   * of its own), and the post's accounts whose delivery was removed elsewhere:
   * kept on the post, never scheduled from here.
   */
  held: Set<string>
  /** Accounts whose delivery was removed elsewhere in this opening: planned again only when re-ticked. */
  vanished: Set<string>
  /** Accounts the post went to, or is going to, directly: remembered for the whole opening. */
  direct: Set<string>
  /** The post's accounts whose delivery was removed elsewhere: kept on the post (and their copy), unplanned. */
  kept: Set<string>
  /** A server read has been planned in this opening (a later one is a refresh). */
  resolved: boolean
}

export interface Reconciled {
  /** The composer's next state. */
  next: Plan
  /** The server's plan: the base the next read compares the user's state with. */
  base: Plan
  /** Rows whose time changed elsewhere while the user had changed it here (theirs is kept). */
  keptTimes: string[]
}

/** What a composer holds before the server's plan is known. */
export function openingPlan(openTime: AccountSchedule): Plan {
  return {
    selected: new Set(), schedules: {}, deliveryTime: openTime, perChannelTimes: false,
    scheduleMode: "auto", mixedModes: false, rows: {}, conflictingRows: [], held: new Set(),
    vanished: new Set(), direct: new Set(), kept: new Set(), resolved: false,
  }
}

const sameTime = (left: AccountSchedule | undefined, right: AccountSchedule | undefined) =>
  left?.date === right?.date && left?.time === right?.time

/**
 * The user changed the delivery plan from the server's (`base`): a channel
 * ticked or unticked, a channel's time, the mode. A time the composer filled
 * itself (a draft opens with the next slot) is the plan's, not an edit.
 */
export function planEditedSince(base: PlanState, current: PlanState): boolean {
  if (base.selected.size !== current.selected.size || [...current.selected].some((id) => !base.selected.has(id))) return true
  if ([...current.selected].some((id) => !sameTime(current.schedules[id], base.schedules[id]))) return true
  return current.scheduleMode !== base.scheduleMode || current.mixedModes !== base.mixedModes
}

const EDITABLE_MODE_STATUSES = new Set(["pending", "publishing", "reminded", "failed"])
/** A row that is the account's history, not a delivery to come. */
const HISTORY_STATUSES = new Set(["cancelled", "skipped"])

/** The post's accounts as saved: its primary and every account marked for it, live ones only. */
function postMembers(post: Pick<Post, "socialConnectionId" | "perConnectionSettings">, live: (id: string | null | undefined) => id is string): Set<string> {
  const marked = Object.entries(post.perConnectionSettings ?? {})
    .filter(([, settings]) => settings?.target === true)
    .map(([id]) => id)
  return new Set([post.socialConnectionId, ...marked].filter(live))
}

/**
 * The channels an opened post was saved for, before its deliveries are read:
 * what the composer shows ticked-but-pending while the plan loads.
 */
export function savedPostMembers(
  post: Pick<Post, "socialConnectionId" | "perConnectionSettings">,
  connectors: readonly { id: string }[],
): Set<string> {
  return postMembers(post, (id): id is string => !!id && connectors.some((c) => c.id === id))
}

/** The plan the server's facts give, with no edit of the user's. */
function serverPlan(
  source: PlanSource & { rows: readonly ScheduledPost[]; connectors: readonly { id: string }[] },
  base: Plan,
): Plan {
  const { post, connectors, openTime } = source
  const live = (id: string | null | undefined): id is string => !!id && connectors.some((c) => c.id === id)
  const hydration = hydrateScheduleRows([...source.rows])
  const rows = hydration.rowsByConnection
  const rowed = Object.keys(rows)

  const members = postMembers(post, live)

  const vanished = new Set(base.vanished)
  for (const id of Object.keys(base.rows)) if (!rows[id]) vanished.add(id)
  for (const id of rowed) vanished.delete(id)
  // One the post still names stays its account (its copy too), unplanned.
  const kept = new Set([...vanished].filter((id) => members.has(id)))

  // Went (or is going) out directly: a sent delivery in every opening, like a
  // published row — held, never planned again from here (a post that went out
  // only by Publish now opened as unsent, and Schedule posted it again);
  // once known, held till the opening ends — a refresh with no row left
  // does not make it a new delivery. The same text again is Duplicate's.
  const directNow = [...(post.deliveredConnectionIds ?? []), ...(post.publishingConnectionIds ?? [])]
  const direct = new Set([...base.direct, ...directNow].filter((id) => !rows[id]))
  const held = new Set([...direct, ...kept])

  const selected = new Set<string>()
  for (const [id, row] of Object.entries(rows)) {
    if (!HISTORY_STATUSES.has(row.status) || members.has(id)) selected.add(id)
  }
  if (rowed.length > 0) {
    // An account the post is for with no delivery yet (one that needed a
    // reconnect when the rest were scheduled) is still one of its channels.
    for (const id of draftTargetConnectionIds(post, connectors)) if (!rows[id]) selected.add(id)
  } else if (base.resolved) {
    // A refresh that finds no row: the opening's plan, less what went (above).
    for (const id of base.selected) selected.add(id)
  } else {
    for (const id of draftTargetConnectionIds(post, connectors)) selected.add(id)
    if (selected.size === 0 && live(post.socialConnectionId)) selected.add(post.socialConnectionId)
    const review = source.activeConnectionId
    if (live(review) && !selected.has(review)) {
      // A one-account post opened on another account reviews that delivery: it
      // is the destination (the post's own account stays its primary on save).
      if (selected.size <= 1) selected.clear()
      selected.add(review)
    }
  }
  for (const id of [...selected]) {
    if (held.has(id) || vanished.has(id) || (!rows[id] && !live(id))) selected.delete(id)
  }

  const plannedRows = Object.values(rows)
    .filter((row) => isBulkRetimable(row.status))
    .sort((left, right) => new Date(left.scheduledAt).getTime() - new Date(right.scheduledAt).getTime())
  const rowTime = plannedRows[0] ? isoToSchedule(plannedRows[0].scheduledAt) : null
  const schedules: Record<string, AccountSchedule> = {}
  for (const id of selected) schedules[id] = rows[id] ? isoToSchedule(rows[id].scheduledAt) : rowTime ?? openTime
  const editable = Object.values(rows).filter((row) => EDITABLE_MODE_STATUSES.has(row.status))

  return {
    selected,
    schedules,
    deliveryTime: rowTime ?? openTime,
    perChannelTimes: new Set(plannedRows.map((row) => new Date(row.scheduledAt).getTime())).size > 1,
    // Rows of one mode: it is the plan's; mixed modes stay each row's until the user picks one.
    scheduleMode: hydration.hasMixedModes ? "auto" : editable[0]?.mode ?? "auto",
    mixedModes: hydration.hasMixedModes,
    rows,
    conflictingRows: hydration.conflictingActiveRows,
    held,
    vanished,
    direct,
    kept,
    resolved: true,
  }
}

/**
 * The plan for `source` with the user's edits since `base` kept; `null` while
 * the post's rows or accounts are still unknown (nothing is planned meanwhile).
 */
export function reconcilePlan(source: PlanSource, base: Plan, current: PlanState): Reconciled | null {
  if (source.rows === UNRESOLVED || source.connectors === UNRESOLVED) return null
  const fresh = serverPlan({ ...source, rows: source.rows, connectors: source.connectors }, base)

  const added = [...current.selected].filter((id) => !base.selected.has(id))
  const removed = new Set([...base.selected].filter((id) => !current.selected.has(id)))
  const selected = new Set([...fresh.selected].filter((id) => !removed.has(id)))
  // A channel the user ticked is theirs — one kept unplanned is planned again —
  // and one the post went to directly goes again only if that was known when they
  // ticked it (it would be sent twice for a Publish now made elsewhere meanwhile).
  const readded = added.filter((id) => !fresh.direct.has(id) || base.direct.has(id))
  for (const id of readded) selected.add(id)
  // One the user took off the post in this opening leaves it, its row gone or not.
  const kept = new Set([...fresh.kept].filter((id) => !readded.includes(id) && !removed.has(id)))

  const keptTimes: string[] = []
  const schedules: Record<string, AccountSchedule> = { ...current.schedules }
  for (const [id, time] of Object.entries(fresh.schedules)) {
    const mine = current.schedules[id]
    const was = base.schedules[id]
    // A time is the user's when they changed it from the plan's — or, picked
    // before any plan, from the opening's own time (a tick alone takes that).
    const changed = !!mine && (was === undefined ? !sameTime(mine, base.deliveryTime) : !sameTime(mine, was))
    if (!changed) {
      schedules[id] = time
    } else if (fresh.rows[id] && !sameTime(time, mine) && (was === undefined || !sameTime(time, was))) {
      keptTimes.push(id)
    }
  }

  const modeEdited = current.scheduleMode !== base.scheduleMode || current.mixedModes !== base.mixedModes
  const next: Plan = {
    ...fresh,
    selected,
    kept,
    held: new Set([...fresh.direct, ...kept]),
    vanished: new Set([...fresh.vanished].filter((id) => !readded.includes(id))),
    schedules,
    deliveryTime: sameTime(current.deliveryTime, base.deliveryTime) ? fresh.deliveryTime : current.deliveryTime,
    perChannelTimes: current.perChannelTimes === base.perChannelTimes ? fresh.perChannelTimes : current.perChannelTimes,
    scheduleMode: modeEdited ? current.scheduleMode : fresh.scheduleMode,
    mixedModes: modeEdited ? current.mixedModes : fresh.mixedModes,
  }
  return { next, base: fresh, keptTimes }
}
