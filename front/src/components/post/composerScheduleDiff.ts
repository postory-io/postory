/**
 * Pure delivery-plan arithmetic for the composer.
 *
 * Three decisions live here because getting any of them wrong costs a real
 * delivery, and none of them need React to be tested:
 *
 *  1. **Is this row changed?** The backend serializes `scheduled_at` as
 *     `2026-09-01T10:00:00Z` while the composer re-serializes the same instant
 *     as `2026-09-01T10:00:00.000Z`. Comparing the strings marks EVERY hydrated
 *     row as a rewrite: untouched rows get re-armed, past rows block saving and
 *     terminal rows get resurrected. Compare instants, floored to the minute —
 *     the inputs only express minutes, so a stored value with seconds is the
 *     same delivery, not an edit.
 *  2. **Which rows may the plan write?** A published row is history and a
 *     publishing row is in flight: the API refuses to update or remove either
 *     (409), and a plan save must never fail because of a row the user cannot
 *     act on. Re-timing a published account creates a NEW delivery instead.
 *  3. **Which accounts is this save actually arming?** Only those rows need the
 *     reconnect / auto-publish gates. An untouched delivery on a broken account
 *     must not block edits to the healthy ones.
 */
import type { AccountSchedule } from "@/components/post/accountSchedule"
import type {
  ScheduledPost,
  ScheduledPostMode,
  ScheduledPostStatus,
} from "@/types/scheduled-post"

const MINUTE_MS = 60_000

function instantMinute(value: string | null | undefined): number | null {
  if (!value) return null
  const ms = new Date(value).getTime()
  return Number.isNaN(ms) ? null : Math.floor(ms / MINUTE_MS)
}

/**
 * `{date, time}` → ISO instant, or null when the pair is incomplete. A cleared
 * time input fires `change` with "", making `${date}T:00` an Invalid Date whose
 * `toISOString()` throws.
 */
export function scheduleToIso(schedule: AccountSchedule | undefined | null): string | null {
  if (!schedule?.date || !schedule?.time) return null
  const parsed = new Date(`${schedule.date}T${schedule.time}:00`)
  return Number.isNaN(parsed.getTime()) ? null : parsed.toISOString()
}

/**
 * A local date and time the clock skips (02:30 on a spring-forward day): the
 * browser moves it to the next real hour, so the post would go out at a time
 * nobody picked. The autumn hour that happens twice is not this.
 */
export function isSkippedLocalTime(schedule: AccountSchedule | undefined | null): boolean {
  if (!schedule?.date || !schedule?.time) return false
  const parsed = new Date(`${schedule.date}T${schedule.time}:00`)
  if (Number.isNaN(parsed.getTime())) return false
  const pad = (n: number) => String(n).padStart(2, "0")
  const date = `${parsed.getFullYear()}-${pad(parsed.getMonth() + 1)}-${pad(parsed.getDate())}`
  return date !== schedule.date || `${pad(parsed.getHours())}:${pad(parsed.getMinutes())}` !== schedule.time.slice(0, 5)
}

/** Same delivery moment, whatever wire format each side used to spell it. */
export function sameScheduleInstant(
  left: string | null | undefined,
  right: string | null | undefined,
): boolean {
  const a = instantMinute(left)
  const b = instantMinute(right)
  return a !== null && b !== null && a === b
}

/** True when saving would write this row: a new delivery, or a re-timed one. */
export function isScheduleWrite(
  existing: Pick<ScheduledPost, "scheduledAt"> | undefined | null,
  iso: string | null,
): boolean {
  if (!iso) return false
  if (!existing) return true
  return !sameScheduleInstant(existing.scheduledAt, iso)
}

/**
 * The account already has this post: `published`, or `superseded` — a failed
 * row the account got later through another delivery. History:
 * a new time schedules the account again (a new row), never revives the old one.
 */
export function isDeliveredHistory(status: ScheduledPostStatus): boolean {
  return status === "published" || status === "superseded"
}

/**
 * Already on the platform (`isDeliveredHistory`) or mid-flight (`publishing`).
 * The delivery plan may neither re-time nor remove these — the API refuses
 * both (409) — so the composer treats them as history and leaves them alone.
 */
export function isSettledDelivery(status: ScheduledPostStatus): boolean {
  return isDeliveredHistory(status) || status === "publishing"
}

/**
 * The account has this post and the user picked it again: its row holds a time that is not
 * the delivered one, so a save adds a new delivery. A time half typed is still a pick.
 */
export function goesAgain(
  row: Pick<ScheduledPost, "status" | "scheduledAt"> | undefined,
  schedule: AccountSchedule | undefined,
): boolean {
  if (!row || !schedule || !isDeliveredHistory(row.status)) return false
  return !sameScheduleInstant(row.scheduledAt, scheduleToIso(schedule))
}

/**
 * The account has this post, or is getting it now, and this save sends it nothing more: a settled
 * delivery the user has not picked again (`goesAgain`).
 */
export function isSentDelivery(
  row: Pick<ScheduledPost, "status" | "scheduledAt"> | undefined,
  schedule: AccountSchedule | undefined,
): boolean {
  if (!row || !isSettledDelivery(row.status)) return false
  return !goesAgain(row, schedule)
}

/**
 * The post's channels this edit is written for: the ones it still goes to. One it already went to stays the
 * post's, with no tab, preview, counter or limit of its own. Once every one is out, all of them: what was sent.
 */
export function channelsToSend(
  postConnectionIds: ReadonlySet<string>,
  existingRows: Record<string, ScheduledPost>,
  schedules: Record<string, AccountSchedule>,
): ReadonlySet<string> {
  const toSend = [...postConnectionIds].filter((id) => !isSentDelivery(existingRows[id], schedules[id]))
  return toSend.length > 0 ? new Set(toSend) : postConnectionIds
}

/**
 * Publish now may send this account a fresh delivery: a queued one gives way on the server
 * (`back/app/services/publish/takeover.py`). One already out only when the user picked
 * it again (`goesAgain`); never one on its way, nor one the network may hold already (live thread parts, an outcome it never confirmed: the
 * server's `may_be_live`) — only that row's own retry resumes it.
 */
export function publishNowTakes(
  row: Pick<ScheduledPost, "status" | "scheduledAt" | "publishedPartCount" | "failureCode" | "mediaReason"> | undefined,
  schedule: AccountSchedule | undefined,
): boolean {
  if (!row) return true
  if (isSettledDelivery(row.status)) return goesAgain(row, schedule)
  if ((row.publishedPartCount ?? 0) > 0) return false
  return row.failureCode !== "outcome_unconfirmed" && row.mediaReason !== "youtube_upload_unconfirmed"
}

/** A delivery still queued (or a reminder still open), which a Publish now cancels. */
export function isQueuedDelivery(status: ScheduledPostStatus | undefined): boolean {
  return status === "pending" || status === "reminded"
}

/**
 * A row the footer's one time may move: a delivery still planned. A released
 * (cancelled, skipped), failed or reminded row is moved only by its own time
 * in the per-channel list — a shared-time change re-arming a channel the user
 * cancelled would publish it.
 */
export function isBulkRetimable(status: ScheduledPostStatus): boolean {
  return status === "pending"
}

/**
 * Rows whose mode a plan save may change on its own, with no new time. A failed
 * row counts: it is still the delivery the user is planning.
 *
 * A released row (cancelled/skipped) does NOT — relabelling a row nobody will
 * deliver is noise. But re-timing one revives it as `pending`, and then the mode
 * the radiogroup shows has to travel with it; see `isModeWrite`.
 */
export function isModeEditable(status: ScheduledPostStatus): boolean {
  return status === "pending" || status === "failed"
}

/**
 * True when the save must carry `mode` for this row.
 *
 * The second half is the whole point: a cancelled or skipped row that gets a new
 * time comes back as `pending`, and the backend keeps its OLD mode unless the
 * entry names one. Omitting it silently auto-publishes (and charges a publish
 * credit for) a delivery the user just asked to only be reminded about — while
 * the composer shows "Remind to post". `mode` is accepted for every editable
 * status, so sending it with the revival is both legal and required.
 */
export function isModeWrite(
  existing: Pick<ScheduledPost, "status" | "mode">,
  nextMode: ScheduledPostMode,
  timeChanged: boolean,
): boolean {
  if (existing.mode === nextMode) return false
  return isModeEditable(existing.status) || timeChanged
}

/**
 * Rows that must be resolved before the whole plan switches mode. Terminal rows
 * (published/cancelled/skipped) are ignored: their mode is a historical fact,
 * not something the next save will send.
 */
export function blocksBulkModeChange(
  row: Pick<ScheduledPost, "status" | "mode">,
  nextMode: ScheduledPostMode,
): boolean {
  if (row.mode === nextMode) return false
  return row.status === "publishing" || row.status === "reminded"
}

export interface DeliveryPlanCreate {
  socialConnectionId: string
  scheduledAt: string
  mode: ScheduledPostMode
}

export interface DeliveryPlanUpdate {
  scheduledPostId: string
  scheduledAt?: string
  mode?: ScheduledPostMode
  expectScheduledAt?: string
  expectStatus?: ScheduledPostStatus
}

/** The read of a row the plan removes: refused (409 `delivery_changed`) once it no longer holds. */
export interface DeliveryPlanRemoval {
  scheduledPostId: string
  expectScheduledAt: string
  expectStatus: ScheduledPostStatus
}

export interface DeliveryPlanDiff {
  create: DeliveryPlanCreate[]
  update: DeliveryPlanUpdate[]
  removeIds: string[]
  /** One per `removeIds` entry: the read each removal acts on. */
  expectRemoved: DeliveryPlanRemoval[]
  /** Accounts this save creates or re-arms — the only ones the auto gates apply to. */
  writeConnectionIds: string[]
  /** Selected-off rows we refuse to remove because they are already live. */
  keptSettledConnectionIds: string[]
  isEmpty: boolean
}

export interface DeliveryPlanDiffInput {
  selectedIds: Iterable<string>
  schedules: Record<string, AccountSchedule>
  existingRows: Record<string, ScheduledPost>
  modeFor: (connectionId: string) => ScheduledPostMode
}

/**
 * The exact create/update/remove the composer would send for the current
 * selection. Rows the user never touched appear nowhere in it.
 */
export function buildDeliveryPlanDiff({
  selectedIds,
  schedules,
  existingRows,
  modeFor,
}: DeliveryPlanDiffInput): DeliveryPlanDiff {
  const selected = new Set(selectedIds)
  const create: DeliveryPlanCreate[] = []
  const update: DeliveryPlanUpdate[] = []
  const removeIds: string[] = []
  const expectRemoved: DeliveryPlanRemoval[] = []
  const writeConnectionIds: string[] = []
  const keptSettledConnectionIds: string[] = []

  for (const connectionId of selected) {
    const iso = scheduleToIso(schedules[connectionId])
    if (!iso) continue
    const existing = existingRows[connectionId]
    const mode = modeFor(connectionId)

    if (!existing) {
      create.push({ socialConnectionId: connectionId, scheduledAt: iso, mode })
      writeConnectionIds.push(connectionId)
      continue
    }

    if (isSettledDelivery(existing.status)) {
      // History. Picking a new time schedules the account AGAIN (a second row);
      // anything else about a settled row is left untouched. `publishing` is
      // excluded from that too — a second row while one is in flight would be a
      // duplicate active delivery.
      if (isDeliveredHistory(existing.status) && isScheduleWrite(existing, iso)) {
        create.push({ socialConnectionId: connectionId, scheduledAt: iso, mode })
        writeConnectionIds.push(connectionId)
      }
      continue
    }

    const timeChanged = isScheduleWrite(existing, iso)
    const modeChanged = isModeWrite(existing, mode, timeChanged)
    if (!timeChanged && !modeChanged) continue
    update.push({
      scheduledPostId: existing.id,
      // Every update carries the read it changes, a mode-only one too: a
      // delivery moved or cancelled in another tab since is refused (409
      // `delivery_changed`), never moved or relabelled from a state the user
      // no longer sees.
      expectScheduledAt: existing.scheduledAt,
      expectStatus: existing.status,
      ...(timeChanged ? { scheduledAt: iso } : {}),
      ...(modeChanged ? { mode } : {}),
    })
    writeConnectionIds.push(connectionId)
  }

  for (const [connectionId, row] of Object.entries(existingRows)) {
    if (selected.has(connectionId)) continue
    if (isSettledDelivery(row.status)) {
      keptSettledConnectionIds.push(connectionId)
      continue
    }
    removeIds.push(row.id)
    expectRemoved.push({ scheduledPostId: row.id, expectScheduledAt: row.scheduledAt, expectStatus: row.status })
  }

  return {
    create,
    update,
    removeIds,
    expectRemoved,
    writeConnectionIds,
    keptSettledConnectionIds,
    isEmpty: create.length === 0 && update.length === 0 && removeIds.length === 0,
  }
}
