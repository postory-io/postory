/**
 * What a post's delivery rows and its connectors actually mean for a card.
 *
 * Pure, so the Scheduled tab's grouping order, the chip states and the
 * per-account text a card shows can be tested without a DOM.
 */
import { platformName, accountLabel } from "@/lib/platformNames"
import { resolveAccountParts } from "@/lib/accountParts"
import type { ConnectorResponse } from "@/types/connector"
import type { Post } from "@/types/post"
import type { ScheduledPost, ScheduledPostStatus } from "@/types/scheduled-post"

/** Rows that can still deliver or still need the user. Mirrors BE ACTIVE_STATUSES. */
export const LIVE_ROW_STATUSES: ReadonlySet<ScheduledPostStatus> = new Set([
  "pending",
  "publishing",
  "failed",
  "reminded",
])

/** Rows that will fire on their own (a failed row will not). */
const ACTIVE_ROW_STATUSES: ReadonlySet<ScheduledPostStatus> = new Set([
  "pending",
  "publishing",
  "reminded",
])

/** Live rows only — the ones that define a card's delivery identity. */
export function liveDeliveryRows(rows: ScheduledPost[]): ScheduledPost[] {
  return rows.filter((row) => LIVE_ROW_STATUSES.has(row.status))
}

/**
 * The rows whose attachments a card shows: the live ones, else the ones that
 * went out — a published TikTok delivery's photos in the order it sent them,
 * not the draft's older order.
 */
export function cardMediaRows(rows: ScheduledPost[]): ScheduledPost[] {
  const live = liveDeliveryRows(rows)
  return live.length ? live : rows.filter((row) => row.status === "published")
}

/**
 * This row CLAIMS the delivery slot for its (post, account) pair: a publish-now
 * to that account is refused with 409 while it stands.
 *
 * Mirrors `back/app/services/publish/claims.py`, and the difference from
 * `ACTIVE_ROW_STATUSES` is the reminder mode: the scheduler only ever picks up
 * `mode == "auto"`, so a pending reminder never sends by itself and counting it
 * would refuse exactly the publish it is nudging for. A `publishing` row of
 * EITHER mode is at the platform right now, so it is a claim.
 *
 * A mirror rather than a read off the wire because that 409 carries only a prose
 * `detail` — the API exposes no machine-readable code to branch on.
 */
export function claimsDeliverySlot(row: ScheduledPost): boolean {
  if (row.status === "publishing") return true
  return row.status === "pending" && row.mode === "auto"
}

function earliestMs(rows: ScheduledPost[]): number {
  if (rows.length === 0) return Number.NaN
  return Math.min(...rows.map((row) => new Date(row.scheduledAt).getTime()))
}

/**
 * The instant the Scheduled tab files a post under: its next live delivery
 * first, then a failure that needs fixing, and only then settled history — so a
 * post whose one remaining delivery is tomorrow is not filed under the day some
 * other account's row was cancelled.
 */
export function groupingInstantMs(rows: ScheduledPost[]): number {
  const active = rows.filter((row) => ACTIVE_ROW_STATUSES.has(row.status))
  if (active.length > 0) return earliestMs(active)
  const failed = rows.filter((row) => row.status === "failed")
  if (failed.length > 0) return earliestMs(failed)
  return earliestMs(rows)
}

/** Display name for a platform id: its catalog label ("X", "Threads"); "account" for none. */
export function platformLabel(platform: string | null | undefined): string {
  return platform ? platformName(platform) : "account"
}

export interface RowHold {
  /** Why it is held; the chip words it in the app language. */
  kind: "reconnect" | "suspended" | "paused"
  /** Where the fix lives, when there is one. */
  href?: string
}

/**
 * Why a row will not go out on time even though it still reads "Scheduled":
 * a dead token, a paused plan or an account suspended by the plan cap.
 */
export function rowHoldReason(connector: ConnectorResponse | undefined): RowHold | null {
  if (!connector) return null
  const tokenDead =
    (connector.token_status != null && connector.token_status !== "valid") ||
    connector.requires_reauth === true
  if (tokenDead) return { kind: "reconnect", href: "/settings/channels" }
  if (connector.suspended) return { kind: "suspended", href: "/settings/channels" }
  if (connector.is_plan_paused) return { kind: "paused" }
  return null
}

function settingsFor(post: Post, connectionId: string | null | undefined) {
  if (!connectionId) return undefined
  return post.perConnectionSettings?.[connectionId]
}

/** Canonical parts: part 1 = post.content, parts 2..N = segments. */
export function canonicalParts(post: Post): string[] {
  return [post.content, ...post.segments.map((segment) => segment.content)]
}

/**
 * The parts that will really go out to one account (`resolveAccountParts`, the server's
 * `effective_post_parts`): parts_override, else content_override alone, else the canonical
 * post — part 1 alone on a network that posts one part (`platform`; unknown: every part).
 */
export function effectivePartsFor(
  post: Post,
  connectionId: string | null | undefined,
  platform?: string | null,
): string[] {
  const settings = settingsFor(post, connectionId)
  // `""` too: an Instagram/Facebook account's own blank caption.
  const text = typeof settings?.contentOverride === "string" ? settings.contentOverride : undefined
  return [...resolveAccountParts(canonicalParts(post), { parts: settings?.partsOverride, text }, platform)]
}

/** That account's own part 1, or null when it inherits the Original. */
export function firstPartOverride(post: Post, connectionId: string | null | undefined): string | null {
  const settings = settingsFor(post, connectionId)
  return settings?.partsOverride?.[0] ?? settings?.contentOverride ?? null
}

/** Full per-account parts override, or null when the account inherits. */
export function partsOverrideFor(
  post: Post,
  connectionId: string | null | undefined,
): string[] | null {
  const parts = settingsFor(post, connectionId)?.partsOverride
  return parts && parts.length > 0 ? [...parts] : null
}

/** How many parts this account gets — the "m" in "1 of 3 parts posted" (`platform`: its network's). */
export function partCountFor(post: Post, connectionId: string | null | undefined, platform?: string | null): number {
  return effectivePartsFor(post, connectionId, platform).length
}

/** Accounts carrying their own copy (text or thread parts). */
export function customizedConnectionIds(post: Post): string[] {
  const settings = post.perConnectionSettings ?? {}
  return Object.keys(settings).filter((id) => {
    const entry = settings[id]
    return typeof entry?.contentOverride === "string" || Boolean(entry?.partsOverride?.length)
  })
}

/**
 * Handles of the accounts a post keeps a stored version for, for the draft-card
 * "Versions for @a, @b" hint. Ids we can't resolve to a connector are dropped.
 */
export function versionAccountHandles(post: Post, connectors: ConnectorResponse[]): string[] {
  const byId = new Map(connectors.map((connector) => [connector.id, connector]))
  const handles: string[] = []
  for (const id of customizedConnectionIds(post)) {
    const connector = byId.get(id)
    if (connector?.platform_username) handles.push(accountLabel(connector))
  }
  return handles
}

/**
 * The text the X-link guard must read before publishing to one target account.
 *
 * The card edits ONE field: the single-delivery account's override, or the
 * canonical post when there is no single delivery account. On-screen (possibly
 * unsaved) text is therefore only the truth for a target that publishes from
 * that same field — every other target gets its own stored effective part 1,
 * which is what the server will resolve.
 */
export function guardFirstPartFor(input: {
  post: Post
  targetConnectionId: string
  /** The account whose version this card is editing, if any. */
  cardEditsConnectionId: string | null
  /** Part 1 as it currently reads on the card. */
  onScreenFirstPart: string
}): string {
  const { post, targetConnectionId, cardEditsConnectionId, onScreenFirstPart } = input
  const targetHasOwnCopy = firstPartOverride(post, targetConnectionId) !== null
  const sharesTheEditedField =
    targetConnectionId === cardEditsConnectionId ||
    (!targetHasOwnCopy && cardEditsConnectionId === null)
  if (sharesTheEditedField) return onScreenFirstPart
  return effectivePartsFor(post, targetConnectionId)[0] ?? ""
}

/**
 * One row the page must keep watching: it is mid-flight, or it is an auto row
 * that just came due and the worker has not reported back yet.
 */
export function isInFlightRow(row: ScheduledPost, nowMs: number): boolean {
  if (row.status === "publishing") return true
  if (row.status !== "pending" || row.mode !== "auto") return false
  const at = new Date(row.scheduledAt).getTime()
  return at <= nowMs && at >= nowMs - 2 * 60_000
}

/**
 * True while the page should keep polling: a delivery is mid-flight, or an auto
 * row just came due and the worker has not reported back yet.
 */
export function hasInFlightDelivery(rows: ScheduledPost[], nowMs: number): boolean {
  return rows.some((row) => isInFlightRow(row, nowMs))
}
