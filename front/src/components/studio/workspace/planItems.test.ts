import { describe, expect, it } from "vitest"

import { weekBeside, weekEndOf, weekStartOf } from "./planDates"
import { dayKey, freeAccountsAt, planDays, planMoveBlock, type PlanPostEntry } from "./planItems"
import type { PlanItemView, StudioAccountRef } from "./types"

const account = (id: string, platform: string): StudioAccountRef =>
  ({ id, platform, platform_username: id, platform_display_name: null, platform_avatar_url: null })
const X = account("x", "x")
const THREADS = account("t", "threads")
const AT = "2026-12-01T10:00:00.123456Z"
const NOW = new Date("2026-11-30T10:00:00Z")

const row = (o: Partial<PlanItemView>): PlanItemView => ({ id: "r", kind: "scheduled", accountId: "x", at: AT, postId: "p", status: "pending", ...o })
const cards = (items: PlanItemView[], group: PlanItemView[] = [], channels: string[] = []) =>
  [...planDays(items, [X, THREADS], channels, NOW, group).values()].flat().filter((e): e is PlanPostEntry => e.type === "post")

describe("a card is its post whole", () => {
  it("takes the rows outside the plan, and they make no card or slot of their own", () => {
    const other = row({ id: "o", accountId: "t", postId: "other" })
    const [card, ...rest] = cards([row({})], [row({ id: "g", accountId: "t" }), other])
    expect(rest).toEqual([])
    expect(card.rows.map((r) => r.accountId)).toEqual(["x", "t"])
    // A filter on the listed channel keeps the card whole.
    expect(cards([row({})], [row({ id: "g", accountId: "t" })], ["x"])[0].rows).toHaveLength(2)
  })

  it("reads its status, why it failed and its mode from the row the status came from", () => {
    const [card] = cards([row({}), row({ id: "b", accountId: "t", status: "failed", failureCode: "token_expired", mode: "reminder" })])
    expect(card).toMatchObject({ status: "failed", facts: { accountId: "t", failureCode: "token_expired", mode: "reminder" } })
  })

  it("says deleted only when every copy is, and superseded for a failure that went out later", () => {
    const gone = { status: "published", platformDeleted: true }
    expect(cards([row(gone), row({ id: "b", accountId: "t", status: "published" })])[0].facts.platformDeleted).toBe(false)
    expect(cards([row(gone), row({ id: "b", accountId: "t", ...gone })])[0].facts.platformDeleted).toBe(true)
    expect(cards([row({ status: "failed", superseded: true })])[0].status).toBe("superseded")
  })

  it("is overdue as a reminder nobody posted", () => {
    const past = new Date(NOW.getTime() - 60_000).toISOString()
    expect(cards([row({ at: past, mode: "reminder" })])[0].overdue).toBe(true)
    expect(cards([row({ at: past, mode: "auto" })])[0].overdue).toBe(false)
  })
})

describe("what moves", () => {
  const block = (...statuses: string[]) => planMoveBlock({ kind: "scheduled", rows: statuses.map((status) => row({ status })) }, true)
  it("is a card queued on every channel, or a draft", () => {
    expect(block("pending", "pending")).toBeNull()
    expect(planMoveBlock({ kind: "draft", rows: [row({ kind: "draft", status: null })] }, true)).toBeNull()
  })
  it.each([
    [["published"], "posted"], [["publishing", "published"], "posted"], [["reminded"], "reminded"], [["failed", "failed"], "failed"],
    [["pending", "published"], "mixed"], [["pending", "failed"], "mixed"], [["pending", "reminded"], "mixed"],
  ])("refuses %s as %s", (statuses, why) => expect(block(...statuses)).toBe(why))
  it("refuses one whose other channels the plan was not told", () => {
    expect(planMoveBlock({ kind: "draft", rows: [row({ kind: "draft" })] }, false)).toBe("unknown")
  })
})

describe("free slots", () => {
  const slot = (accountId: string, at: string): PlanItemView => ({ id: `slot:${accountId}:${at}`, kind: "slot", accountId, at })
  it("are one per time, gone once past, and read for every account whatever the filter", () => {
    const past = new Date(NOW.getTime() - 1).toISOString()
    const items = [slot("x", "2026-12-01T10:00:00Z"), slot("t", "2026-12-01T10:00:00+00:00"), slot("x", past)]
    const entries = [...planDays(items, [X, THREADS], ["x"], NOW).values()].flat()
    expect(entries).toHaveLength(1)
    expect(entries[0]).toMatchObject({ type: "slot", accountIds: ["x"] })
    expect([...freeAccountsAt(items, "2026-12-01T10:00:00.000Z")]).toEqual(["x", "t"])
  })
})

describe("the plan's days", () => {
  const local = (y: number, m: number, d: number) => new Date(y, m, d).toISOString()
  it("end at the local midnight seven days on, over a clock change too", () => {
    for (const first of [local(2026, 9, 19), local(2026, 9, 26), local(2027, 2, 22)]) {
      const start = new Date(first)
      expect(weekEndOf(first)).toBe(new Date(start.getFullYear(), start.getMonth(), start.getDate() + 7).toISOString())
      expect(dayKey(new Date(new Date(weekEndOf(first)).getTime() - 1))).toBe(dayKey(new Date(start.getFullYear(), start.getMonth(), start.getDate() + 6)))
    }
  })
  it("skip no day going back or on from a Thursday range", () => {
    const thursday = local(2026, 11, 3)
    expect(weekBeside(thursday, -1)).toBe(local(2026, 10, 30)) // Mon 30 Nov – Sun 6 Dec holds Wed 2 Dec
    expect(weekBeside(thursday, 1)).toBe(local(2026, 11, 7)) // Mon 7 Dec; the range ended Wed 9 Dec
    const monday = local(2026, 11, 7)
    expect(weekStartOf(new Date(monday))).toBe(monday)
    expect(weekBeside(monday, -1)).toBe(local(2026, 10, 30))
    expect(weekBeside(monday, 1)).toBe(local(2026, 11, 14))
  })
})
