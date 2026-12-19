import { describe, expect, it } from "vitest"

import { placementFor, placementLine } from "./accountPlacement"
import type { SessionPostPlacement } from "@/types/session"

const queued: SessionPostPlacement = {
  state: "queued",
  at: "2026-11-18T20:00:00Z",
  connectionIds: ["x1", "bs1"],
  postId: "d1",
}

describe("placementLine", () => {
  it("names every account the card is queued to on any placed account's tab", () => {
    expect(placementFor(queued, "bs1")?.connectionIds).toEqual(["bs1"])
    expect(placementLine(queued, "bs1")?.connectionIds).toEqual(["x1", "bs1"])
    expect(placementLine(queued, "x1")?.connectionIds).toEqual(["x1", "bs1"])
  })

  it("keeps each account's own time when the accounts were queued apart", () => {
    const apart = { ...queued, times: [
      { connectionId: "x1", at: "2026-11-18T19:00:00Z" },
      { connectionId: "bs1", at: "2026-11-18T20:00:00Z" },
    ] }
    expect(placementLine(apart, "bs1")?.times).toEqual(apart.times)
  })

  it("leaves out an account already out, and an unplaced or sent tab reads its own standing", () => {
    const partly = { ...queued, connectionIds: ["x1", "bs1", "th1"], sent: { th1: "published" as const } }
    expect(placementLine(partly, "bs1")?.connectionIds).toEqual(["x1", "bs1"])
    expect(placementLine(partly, "th1")).toEqual(placementFor(partly, "th1"))
    const onlyX = { ...queued, connectionIds: ["x1"] }
    expect(placementLine(onlyX, "bs1")).toBeNull()
  })
})
