/**
 * `reconcilePlan`: an opened post's plan from the server's facts and the
 * user's edits in this opening — the scenarios of the Codex reviews
 * (round 1: T220-01/02/03/06/07; round 2: R2-01..05; round 3: R3-02, R3-05, R3-13, R3-14).
 */
import { describe, expect, test } from "vitest"

import { makePost } from "@/test/factories/posts"
import { isoToSchedule } from "@/components/post/composerScheduleSeed"
import type { Post } from "@/types/post"
import type { ScheduledPost } from "@/types/scheduled-post"

import {
  UNRESOLVED, openingPlan, reconcilePlan, type Plan, type PlanSource, type PlanState,
} from "./composerPlan"

const connectors = [{ id: "a" }, { id: "b" }, { id: "c" }]
const openTime = { date: "2030-01-01", time: "09:00" }
const AT = "2030-01-07T10:00:00.000Z"
const LATER = "2030-01-07T12:00:00.000Z"

function row(connectionId: string, scheduledAt = AT, status: ScheduledPost["status"] = "pending", mode: ScheduledPost["mode"] = "auto"): ScheduledPost {
  return { id: `r-${connectionId}`, postId: "p1", socialConnectionId: connectionId, scheduledAt, status, mode } as ScheduledPost
}

/** A post for A and B (A primary, B a target). */
function post(extra: Partial<Post> = {}): Post {
  return makePost({
    id: "p1", socialConnectionId: "a", perConnectionSettings: { b: { target: true } }, deliveredConnectionIds: [], ...extra,
  })
}

function source(over: Partial<PlanSource> = {}): PlanSource {
  return { post: post(), rows: [], connectors, openTime, ...over }
}

const stateOf = (plan: Plan): PlanState => ({
  selected: plan.selected, schedules: plan.schedules, deliveryTime: plan.deliveryTime,
  perChannelTimes: plan.perChannelTimes, scheduleMode: plan.scheduleMode, mixedModes: plan.mixedModes,
})

/** The first resolved read of an opening: the composer then holds its plan. */
function opened(over: Partial<PlanSource> = {}) {
  const start = openingPlan(openTime)
  const result = reconcilePlan(source(over), start, stateOf(start))
  if (!result) throw new Error("unresolved")
  return result
}

describe("reconcilePlan", () => {
  test("R2-05/T220-07: nothing is planned before the rows or the accounts are known", () => {
    const start = openingPlan(openTime)
    expect(reconcilePlan(source({ rows: UNRESOLVED }), start, stateOf(start))).toBeNull()
    expect(reconcilePlan(source({ connectors: UNRESOLVED }), start, stateOf(start))).toBeNull()
    // Once both come, the post's accounts are its channels.
    expect([...opened().next.selected].sort()).toEqual(["a", "b"])
  })

  test("R2-01/T220-01: an account the post went to directly is held, whatever order the rows come in", () => {
    // A was published at once (no row); B is scheduled. Read with B's row, never before it.
    const { next } = opened({ post: post({ deliveredConnectionIds: ["a"] }), rows: [row("b")] })
    expect([...next.selected]).toEqual(["b"])
    expect([...next.held]).toEqual(["a"])
  })

  test("R2-02: an account a Publish now is still sending to is held, never scheduled", () => {
    const { next } = opened({ post: post({ publishingConnectionIds: ["a"] }), rows: [row("b")] })
    expect(next.selected.has("a")).toBe(false)
    expect([...next.held]).toEqual(["a"])
  })

  test("A post that went out only by Publish now opens with those accounts held, and one goes again only when ticked knowing it", () => {
    const sent = post({ perConnectionSettings: {}, deliveredConnectionIds: ["a", "b"] })
    const { next, base } = opened({ post: sent })
    expect(next.selected.size).toBe(0)
    expect([...next.held].sort()).toEqual(["a", "b"])
    expect(next.schedules).toEqual({})
    // Ticked again by the user, it is planned through the next read.
    const retick = { ...stateOf(next), selected: new Set(["a"]) }
    const again = reconcilePlan(source({ post: sent }), base, retick)!
    expect([...again.next.selected]).toEqual(["a"])
    // Ticked before a Publish now made elsewhere reached it: never sent twice.
    const draft = opened({ post: post({ perConnectionSettings: {} }) })
    const ticked = { ...stateOf(draft.next), selected: new Set([...draft.next.selected, "b"]) }
    expect(reconcilePlan(source({ post: sent }), draft.base, ticked)!.next.selected.has("b")).toBe(false)
  })

  test("A new account ticked beside a Publish-now delivery is planned, the delivered one stays held", () => {
    const sent = post({ perConnectionSettings: {}, deliveredConnectionIds: ["a"] })
    const first = opened({ post: sent })
    expect(first.next.selected.size).toBe(0)
    const ticked = { ...stateOf(first.next), selected: new Set(["c"]), schedules: { c: openTime } }
    const later = reconcilePlan(source({ post: sent }), first.base, ticked)!
    expect([...later.next.selected]).toEqual(["c"])
    expect([...later.next.held]).toEqual(["a"])
  })

  test("A one-account post opened on another account has that account ticked", () => {
    const { next } = opened({ post: post({ perConnectionSettings: {} }), activeConnectionId: "c" })
    expect([...next.selected]).toEqual(["c"])
  })

  test("The footer's time is a row still planned, never a cancelled one", () => {
    const { next } = opened({ rows: [row("a", "2030-01-05T09:00:00.000Z", "cancelled"), row("b", AT)] })
    expect(next.deliveryTime).toEqual(isoToSchedule(AT))
    expect(next.perChannelTimes).toBe(false)
  })

  test("A later read brings a row's new time unless the user changed it here", () => {
    const first = opened({ rows: [row("a"), row("b")] })
    // An instant apart from AT and LATER, so the edit differs from the server's time in every timezone.
    const mine = isoToSchedule("2030-01-07T08:30:00.000Z")
    const current = { ...stateOf(first.next), schedules: { ...first.next.schedules, b: mine } }
    const later = reconcilePlan(source({ rows: [row("a", LATER), row("b", LATER)] }), first.base, current)!
    expect(later.next.schedules.a).toEqual(isoToSchedule(LATER))
    expect(later.next.schedules.b).toEqual(mine)
    expect(later.keptTimes).toEqual(["b"])
  })

  test("R2-03: a mode changed elsewhere is adopted for rows the user left alone", () => {
    const first = opened({ rows: [row("a"), row("b")] })
    expect(first.next.mixedModes).toBe(false)
    const later = reconcilePlan(source({ rows: [row("a"), row("b", AT, "pending", "reminder")] }), first.base, stateOf(first.next))!
    // B is a reminder now: the rows keep their own modes, so B's is never sent back as auto.
    expect(later.next.mixedModes).toBe(true)
    expect(later.next.rows.b.mode).toBe("reminder")
  })

  test("R2-03: a mode the user picked here stays theirs over a later read", () => {
    const first = opened({ rows: [row("a"), row("b")] })
    const current = { ...stateOf(first.next), scheduleMode: "reminder" as const }
    const later = reconcilePlan(source({ rows: [row("a"), row("b", LATER)] }), first.base, current)!
    expect(later.next.scheduleMode).toBe("reminder")
    expect(later.next.mixedModes).toBe(false)
  })

  test("R2-04: a delivery removed elsewhere leaves the plan; it comes back only when re-ticked", () => {
    const first = opened({ rows: [row("a"), row("b")] })
    const gone = reconcilePlan(source({ rows: [row("a")] }), first.base, stateOf(first.next))!
    expect([...gone.next.selected]).toEqual(["a"])
    // The post still names B as an account; a later read does not bring it back.
    const again = reconcilePlan(source({ rows: [row("a")] }), gone.base, stateOf(gone.next))!
    expect(again.next.selected.has("b")).toBe(false)
    // The user ticks it again: now it is a new delivery of theirs.
    const reticked = { ...stateOf(again.next), selected: new Set(["a", "b"]) }
    const kept = reconcilePlan(source({ rows: [row("a")] }), again.base, reticked)!
    expect([...kept.next.selected].sort()).toEqual(["a", "b"])
  })

  test("a channel the user ticked or unticked here stays so over a later read", () => {
    const first = opened({ rows: [row("a"), row("b")] })
    const current = { ...stateOf(first.next), selected: new Set(["a", "c"]) }
    const later = reconcilePlan(source({ rows: [row("a"), row("b", LATER)] }), first.base, current)!
    expect([...later.next.selected].sort()).toEqual(["a", "c"])
  })

  test("the footer's time and the per-channel switch the user set stay theirs", () => {
    const first = opened({ rows: [row("a"), row("b")] })
    const mine = { date: "2030-02-01", time: "08:00" }
    const current = { ...stateOf(first.next), deliveryTime: mine, perChannelTimes: true }
    const later = reconcilePlan(source({ rows: [row("a", LATER), row("b", LATER)] }), first.base, current)!
    expect(later.next.deliveryTime).toEqual(mine)
    expect(later.next.perChannelTimes).toBe(true)
  })

  test("a channel the user ticked before the rows came is kept when they come", () => {
    const start = openingPlan(openTime)
    const early = { ...stateOf(start), selected: new Set(["c"]), schedules: { c: openTime } }
    const result = reconcilePlan(source({ rows: [row("a")] }), start, early)!
    expect([...result.next.selected].sort()).toEqual(["a", "b", "c"])
  })

  test("An account the post went to directly stays held when its last row goes elsewhere", () => {
    // A was published at once; B, the post's other account, was scheduled.
    const sent = post({ deliveredConnectionIds: ["a"] })
    const first = opened({ post: sent, rows: [row("b")] })
    expect([...first.next.held]).toEqual(["a"])
    // B's delivery is deleted in another tab: the post has no row left.
    const refreshed = reconcilePlan(source({ post: sent, rows: [] }), first.base, stateOf(first.next))!
    expect(refreshed.next.selected.has("a")).toBe(false)
    expect(refreshed.next.held.has("a")).toBe(true)
    expect(refreshed.next.schedules.a).toBeUndefined()
  })

  test("A delivery removed elsewhere leaves the post's account (and its copy) on the post, unplanned", () => {
    const first = opened({ rows: [row("a"), row("b")] })
    const refreshed = reconcilePlan(source({ rows: [row("a")] }), first.base, stateOf(first.next))!
    // No new delivery for B from here...
    expect([...refreshed.next.selected]).toEqual(["a"])
    // ...but B is still one of the post's accounts: kept, so its own copy stays.
    expect(refreshed.next.held.has("b")).toBe(true)

    // The post itself no longer names B (removed there too): B leaves.
    const gone = reconcilePlan(
      source({ post: post({ perConnectionSettings: {} }), rows: [row("a")] }), first.base, stateOf(first.next),
    )!
    expect(gone.next.held.has("b")).toBe(false)

    // B unticked here (its row cancelled from the composer, then gone): it leaves the post.
    const unticked = { ...stateOf(first.next), selected: new Set(["a"]) }
    const left = reconcilePlan(source({ rows: [row("a")] }), first.base, unticked)!
    expect(left.next.held.has("b")).toBe(false)

    // Ticking B again is the user's: it is planned anew.
    const reticked = { ...stateOf(refreshed.next), selected: new Set(["a", "b"]) }
    const again = reconcilePlan(source({ rows: [row("a")] }), refreshed.base, reticked)!
    expect([...again.next.selected].sort()).toEqual(["a", "b"])
    expect(again.next.held.has("b")).toBe(false)
  })

  test("A cancelled or skipped row is history: its channel is ticked only while the post still names it", () => {
    const rows = [row("a"), row("b", AT, "cancelled"), row("c", AT, "skipped")]
    // B and C were taken off the post (its save kept only A).
    const left = opened({ post: post({ perConnectionSettings: {} }), rows })
    expect([...left.next.selected]).toEqual(["a"])
    // Still the post's accounts: ticked, their history kept.
    const kept = opened({ post: post({ perConnectionSettings: { b: { target: true }, c: { target: true } } }), rows })
    expect([...kept.next.selected].sort()).toEqual(["a", "b", "c"])
  })

  test("A time picked before the rows came survives the first read, and its clash with a row is said", () => {
    const start = openingPlan(openTime)
    const picked = { date: "2030-01-08", time: "15:00" }
    const early = { ...stateOf(start), selected: new Set(["a"]), schedules: { a: picked } }
    const result = reconcilePlan(source({ rows: [row("a")] }), start, early)!
    expect(result.next.schedules.a).toEqual(picked)
    expect(result.keptTimes).toEqual(["a"])

    // A tick alone (the footer's opening time) is no pick: the row's time is taken.
    const ticked = { ...stateOf(start), selected: new Set(["a"]), schedules: { a: openTime } }
    const followed = reconcilePlan(source({ rows: [row("a")] }), start, ticked)!
    expect(followed.next.schedules.a).toEqual(isoToSchedule(AT))
    expect(followed.keptTimes).toEqual([])
  })
})
