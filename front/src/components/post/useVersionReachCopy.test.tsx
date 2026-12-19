import { renderHook } from "@testing-library/react"
import { describe, expect, it } from "vitest"
import { makeConnector } from "@/test/factories/connectors"
import { IntlWrapper } from "@/test/render"
import type { SessionPost } from "@/types/session"
import { useVersionReachCopy } from "./useVersionReachCopy"

const x = makeConnector({ platform: "x" })
const threads = makeConnector({ platform: "threads" })
const sky = makeConnector({ platform: "bluesky" })
const connectors = [x, sky, threads]
const ids = [x.id, threads.id, sky.id]

// The card said "Used by all 3 accounts" while Drafts said "Used by 1 of 3 · 2
// customized": it counted text versions only, and a Studio version is thread parts.
describe("the Studio card's multi-account line", () => {
  it("counts parts versions and names where the shared text goes (several: \"have\")", () => {
    const post = { perConnectionSettings: {
      [threads.id]: { partsOverride: ["Tea (Threads)"] },
      [sky.id]: { contentOverride: "Tea (Bluesky)" },
    } } as unknown as SessionPost
    const { result } = renderHook(() => useVersionReachCopy(post, ids, connectors), { wrapper: IntlWrapper })
    expect(result.current.customizedCount).toBe(2)
    expect(result.current.description).toBe("Shared text goes to X · Bluesky, Threads have their own version")
  })

  // An Instagram/Facebook account's emptied caption is
  // stored as "" — its own blank version; null still takes the shared text.
  it("counts an Instagram account's stored blank caption as its own version (one: \"has\")", () => {
    const ig = makeConnector({ platform: "instagram" })
    const post = { perConnectionSettings: {
      [ig.id]: { contentOverride: "" },
      [threads.id]: { contentOverride: null },
    } } as unknown as SessionPost
    const { result } = renderHook(() => useVersionReachCopy(post, [x.id, threads.id, ig.id], [...connectors, ig]), { wrapper: IntlWrapper })
    expect(result.current.customizedCount).toBe(1)
    expect(result.current.description).toBe("Shared text goes to X, Threads · Instagram has its own version")
  })

  it("says nothing extra when every account uses the shared text", () => {
    const post = { perConnectionSettings: {} } as unknown as SessionPost
    const { result } = renderHook(() => useVersionReachCopy(post, ids, connectors), { wrapper: IntlWrapper })
    expect(result.current).toEqual({ customizedCount: 0, description: undefined })
  })

  it("says each account has its own version when none takes the shared text", () => {
    const post = { perConnectionSettings: Object.fromEntries(ids.map((id) => [id, { partsOverride: ["own"] }])) } as unknown as SessionPost
    const { result } = renderHook(() => useVersionReachCopy(post, ids, connectors), { wrapper: IntlWrapper })
    expect(result.current.description).toBe("Each channel has its own version")
  })
})
