import { describe, expect, it } from "vitest"
import type { SessionPost } from "@/types/session"
import type { ConnectorResponse } from "@/types/connector"
import { xTextLimits } from "@/test/factories/networks"
import { accountCharHardLimit, accountPostLength, accountPublishCharLimit, sessionPostLimits, withContentWarnings } from "./sessionPostLimits"

const LONG = "word ".repeat(129).trim() // 644 characters
const thread = {
  id: "p1", post: "Hook", parts: ["Hook", LONG, "Ending"], isThread: true, perConnectionSettings: {},
} as unknown as SessionPost
// `text_limits` as /api/accounts computes them (back: networks/catalog.connection_facts):
// a verified badge is X Premium, no badge and no subscription read leaves the tier unknown.
const account = (platform: string, verified_type: string | null = null) =>
  ({
    id: "c1", platform, verified_type,
    ...(platform === "x" ? { text_limits: xTextLimits(verified_type ? "premium" : "unknown") } : {}),
  }) as ConnectorResponse

const limits = (connector?: ConnectorResponse, post: SessionPost = thread) => sessionPostLimits({
  post, editedContent: post.post, threadEditing: false, postIsThread: post.isThread,
  singleDeliveryConnectionId: null, activeConnector: connector, activePlatform: connector?.platform ?? null,
})

describe("a Studio post against the account it goes to", () => {
  it("caps a free X account at 280 and Premium at the long-form ceiling", () => {
    expect(accountCharHardLimit(account("x"))).toBe(280)
    expect(accountCharHardLimit(account("x", "blue"))).toBe(25000)
    expect(accountCharHardLimit(account("bluesky"))).toBe(300)
  })

  it("names the parts over a free X account's limit", () => {
    expect(limits(account("x"))).toMatchObject({ overLimitBy: LONG.length - 280, overParts: [2], accountLimit: 280 })
  })

  it("finds nothing over for X Premium", () => {
    expect(limits(account("x", "business"))).toMatchObject({ overLimitBy: 0, overParts: [] })
  })

  // An Instagram account's stored "" is its own blank
  // caption, measured as empty — not the shared text; null still measures the shared text.
  it("measures an Instagram account's stored blank caption, not the shared text", () => {
    const shared = "word ".repeat(500).trim() // 2499 characters, over Instagram's 2200
    const ig = account("instagram")
    const single = (contentOverride: string | null) => ({
      id: "p1", post: shared, parts: null, isThread: false, perConnectionSettings: { [ig.id]: { contentOverride } },
    }) as unknown as SessionPost
    expect(limits(ig, single("")).overLimitBy).toBe(0)
    expect(limits(ig, single(null)).overLimitBy).toBeGreaterThan(0)
  })

  it("names no part for a single post: the trim line covers it", () => {
    const single = { ...thread, post: LONG, parts: null, isThread: false } as unknown as SessionPost
    expect(limits(account("x"), single)).toMatchObject({ overLimitBy: LONG.length - 280, overParts: [] })
  })
})

describe("withContentWarnings", () => {
  const masto = { id: "m", platform: "mastodon", text_limits: { limit: 500, publish_limit: 500, tier: null, url_chars: 25 } }

  it("takes a Mastodon content warning off the account's limits, and leaves the rest alone", () => {
    const others = [{ id: "x", platform: "x" }, masto]
    expect(withContentWarnings(others, () => ({ spoiler_text: " " }))).toBe(others)
    const [x, warned] = withContentWarnings(others, () => ({ spoiler_text: "Spoiler ✨" }))
    expect(x).toBe(others[0])
    expect(accountPublishCharLimit(warned)).toBe(491)
    expect(accountPostLength(warned, "https://example.com/a-very-long-path-of-a-link")).toBe(25)
  })
})
