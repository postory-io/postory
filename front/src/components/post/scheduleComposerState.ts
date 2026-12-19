import type { ScheduledPost, ScheduledPostMode } from "@/types/scheduled-post"

const ACTIVE_STATUSES = new Set(["pending", "publishing", "reminded"])

const statusPriority: Record<ScheduledPost["status"], number> = {
  publishing: 0,
  pending: 1,
  reminded: 1,
  failed: 2,
  cancelled: 3,
  skipped: 3,
  published: 3,
  // A failure the account got later: the row that went out speaks for it.
  superseded: 4,
}

/**
 * Any status this module does not rank yet (a newer API value reaching an older
 * client) sorts last. Without the fallback the subtraction below yields NaN,
 * which the spec treats as 0 — the comparator would silently stop ordering and
 * whichever row the API happened to list first would become the representative.
 */
const UNRANKED_STATUS_PRIORITY = Number.MAX_SAFE_INTEGER

function priorityOf(status: ScheduledPost["status"]): number {
  return statusPriority[status] ?? UNRANKED_STATUS_PRIORITY
}

export interface ScheduleHydration {
  rowsByConnection: Record<string, ScheduledPost>
  /** Extra active rows created before one-delivery-per-account was enforced. */
  conflictingActiveRows: ScheduledPost[]
  hasMixedModes: boolean
}

/**
 * Convert API rows into the composer's one-row-per-destination model without
 * silently overwriting legacy conflicts. Active rows win over history; any
 * additional active row is returned separately so the UI can block saving and
 * let the user cancel it explicitly.
 */
export function hydrateScheduleRows(rows: ScheduledPost[]): ScheduleHydration {
  const groups = new Map<string, ScheduledPost[]>()
  for (const row of rows) {
    const group = groups.get(row.socialConnectionId) ?? []
    group.push(row)
    groups.set(row.socialConnectionId, group)
  }

  const rowsByConnection: Record<string, ScheduledPost> = {}
  const conflictingActiveRows: ScheduledPost[] = []

  for (const [connectionId, group] of groups) {
    const ordered = [...group].sort((left, right) => {
      const priority = priorityOf(left.status) - priorityOf(right.status)
      if (priority !== 0) return priority
      return new Date(left.scheduledAt).getTime() - new Date(right.scheduledAt).getTime()
    })
    rowsByConnection[connectionId] = ordered[0]

    const active = ordered.filter((row) => ACTIVE_STATUSES.has(row.status))
    if (active.length > 1) {
      const representativeId = rowsByConnection[connectionId].id
      conflictingActiveRows.push(...active.filter((row) => row.id !== representativeId))
    }
  }

  const modes = new Set<ScheduledPostMode>(
    Object.values(rowsByConnection)
      .filter((row) => ACTIVE_STATUSES.has(row.status) || row.status === "failed")
      .map((row) => row.mode),
  )

  return {
    rowsByConnection,
    conflictingActiveRows,
    hasMixedModes: modes.size > 1,
  }
}
