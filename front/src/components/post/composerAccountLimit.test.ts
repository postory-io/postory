import { createIntl } from "react-intl"
import { describe, expect, it } from "vitest"
import enMessages from "@/locales/en.json"
import { multipartTextError } from "./useComposerValidation"
import { accountCharHardLimit, accountPublishCharLimit, platformDisplayName, strictestTextLimit } from "./sessionPostLimits"
import { setNetworksCatalog, networksSnapshot } from "@/lib/networkLimits"
import { postLength } from "@/lib/postLength"
import { postCharLimit } from "@/types/post"
import { networksCatalog, xTextLimits } from "@/test/factories/networks"

// The composer measures an X post against the account it goes to.
const en = createIntl({ locale: "en", messages: enMessages })
// The tier /api/accounts computes for each (verified_type, subscription_type)
// (back: networks/catalog.text_tier, tests/integration/api/test_networks.py).
const TIER: Record<string, "free" | "premium" | "unknown"> = {
  "none|None": "free", "none|null": "unknown", "null|null": "unknown", "business|None": "premium",
  "none|Basic": "premium", "blue|null": "premium", "null|PremiumPlus": "premium", "blue|None": "premium",
}
const x = (verified_type: string | null, subscription_type: string | null) => {
  const tier = TIER[`${verified_type}|${subscription_type}`]
  if (!tier) throw new Error(`no tier fixture for ${verified_type}|${subscription_type}`)
  return { platform: "x", verified_type, subscription_type, text_limits: xTextLimits(tier) }
}
const FREE = x("none", "None")
const parts = (...texts: string[]) => texts.map((content) => ({ content, mediaIds: [] }))
const LONG = "word ".repeat(80).trim() // 399 characters

describe("multipartTextError against the target X account", () => {
  it("refuses a single post and a thread part over 280 on an account X told us is free", () => {
    expect(multipartTextError(en, FREE, parts(LONG)))
      .toBe("Part 1 exceeds the 280 character limit of an X account without Premium")
    expect(multipartTextError(en, FREE, parts("Hook", LONG)))
      .toBe("Part 2 exceeds the 280 character limit of an X account without Premium")
    expect(multipartTextError(en, FREE, parts("a".repeat(280)))).toBeNull()
  })

  it("passes the same text on Premium, Premium Basic and an account whose subscription is not read yet", () => {
    for (const account of [x("blue", null), x("none", "Basic"), x(null, "PremiumPlus"), x("none", null), x(null, null)]) {
      expect(multipartTextError(en, account, parts("Hook", LONG))).toBeNull()
    }
    expect(multipartTextError(en, x("blue", "None"), parts("a".repeat(25001))))
      .toBe("Part 1 exceeds the 25000 character limit")
  })

  it("keeps Threads at 500 and Bluesky at 300", () => {
    expect(multipartTextError(en, { platform: "threads" }, parts("a".repeat(501))))
      .toBe("Part 1 exceeds the 500 character limit")
    expect(multipartTextError(en, { platform: "bluesky" }, parts("a".repeat(301))))
      .toBe("Part 1 exceeds the 300 character limit")
    expect(multipartTextError(en, { platform: "threads" }, parts("a".repeat(500)))).toBeNull()
    // LinkedIn takes 3,000 (postCharHardLimit), not Bluesky's 300.
    expect(multipartTextError(en, { platform: "linkedin" }, parts("a".repeat(3000)))).toBeNull()
    expect(multipartTextError(en, { platform: "linkedin" }, parts("a".repeat(3001))))
      .toBe("Part 1 exceeds the 3000 character limit")
  })

  it("measures Instagram at 2,200 and Facebook at 63,206, not 300", () => {
    const instagram = { platform: "instagram", verified_type: null, subscription_type: null }
    const facebook = { platform: "facebook", verified_type: null, subscription_type: null }
    expect(multipartTextError(en, instagram, parts("a".repeat(1000)))).toBeNull()
    expect(multipartTextError(en, instagram, parts("a".repeat(2200)))).toBeNull()
    expect(multipartTextError(en, instagram, parts("a".repeat(2300))))
      .toBe("Part 1 exceeds the 2200 character limit")
    expect(multipartTextError(en, facebook, parts("a".repeat(1000)))).toBeNull()
    expect(multipartTextError(en, facebook, parts("a".repeat(63206)))).toBeNull()
    expect(multipartTextError(en, facebook, parts("a".repeat(63207))))
      .toBe("Part 1 exceeds the 63206 character limit")
  })
})

describe("the account limits", () => {
  it("refuses past 280 only for a known-free X account", () => {
    expect(accountPublishCharLimit(FREE)).toBe(280)
    expect(accountPublishCharLimit(x("none", null))).toBe(25000)
    expect(accountPublishCharLimit(x("business", "None"))).toBe(25000)
    expect(accountPublishCharLimit({ platform: "threads" })).toBe(500)
    expect(accountPublishCharLimit({ platform: "bluesky" })).toBe(300)
    expect(accountPublishCharLimit({ platform: "instagram" })).toBe(2200)
    expect(accountPublishCharLimit({ platform: "facebook" })).toBe(63206)
    expect(accountCharHardLimit({ platform: "instagram" })).toBe(2200)
    expect(postCharLimit("instagram")).toBe(2200)
    expect(postCharLimit("facebook")).toBe(63206)
    expect(postCharLimit("x")).toBe(280)
  })

  it("advises 280 unless the account is known paid, Premium Basic included", () => {
    expect(accountCharHardLimit(x("none", null))).toBe(280)
    expect(accountCharHardLimit(x("none", "Basic"))).toBe(25000)
    expect(accountCharHardLimit(x("blue", null))).toBe(25000)
  })
})

describe("the over-limit notice names the account whose limit binds", () => {
  const notice = (connectors: Parameters<typeof strictestTextLimit>[0]) => {
    const { limit, platform } = strictestTextLimit(connectors, [""])!
    return en.formatMessage({ id: "post_studio.composer.over_limit" }, {
      platform: platformDisplayName(platform), limit, count: 1,
    })
  }
  const threads = { platform: "threads" }
  const instagram = { platform: "instagram" }
  const facebook = { platform: "facebook" }

  it("names X and 280 for a free X account ticked with Threads, in either order", () => {
    expect(strictestTextLimit([FREE, threads], [""])).toMatchObject({ limit: 280, platform: "x" })
    expect(strictestTextLimit([threads, FREE], [""])).toMatchObject({ limit: 280, platform: "x" })
    expect(notice([threads, FREE])).toMatch(/^X posts can be up to 280 characters/)
  })

  it("names Threads and 500 when the X account may be Premium", () => {
    expect(strictestTextLimit([x("none", null), threads], [""])).toMatchObject({ limit: 500, platform: "threads" })
    expect(strictestTextLimit([x("blue", "None"), threads], [""])).toMatchObject({ limit: 500, platform: "threads" })
  })

  it("names Instagram and 2,200 for Instagram ticked with Facebook, in either order", () => {
    expect(strictestTextLimit([facebook, instagram], [""])).toMatchObject({ limit: 2200, platform: "instagram" })
    expect(notice([facebook, instagram])).toMatch(/^Instagram posts can be up to 2200 characters/)
    expect(notice([instagram, facebook])).toMatch(/^Instagram posts can be up to 2200 characters/)
  })

  it("keeps a single account's own platform and limit", () => {
    expect(strictestTextLimit([FREE], [""])).toMatchObject({ limit: 280, platform: "x" })
    expect(strictestTextLimit([threads], [""])).toMatchObject({ limit: 500, platform: "threads" })
    expect(strictestTextLimit([facebook], [""])).toMatchObject({ limit: 63206, platform: "facebook" })
    expect(notice([facebook])).toMatch(/^Facebook posts can be up to 63206 characters/)
  })
})

describe("catalog text rules", () => {
  it("uses UTF-16 for Telegram and grapheme clusters for Mastodon", () => {
    expect(postLength("telegram", "👍")).toBe(2)
    expect(postLength("mastodon", "👩‍👧‍👧")).toBe(1)
    const text = "👩‍👧‍👧".repeat(200)
    expect(strictestTextLimit([{ platform: "bluesky" }, { platform: "threads" }], [text]))
      .toEqual({ platform: "threads", limit: 500, count: 1000 })
  })

  it("applies the counting method and link limit to a new catalog id", () => {
    const previous = networksSnapshot()
    const catalog = networksCatalog()
    const base = catalog.networks[0]
    catalog.networks.push({ ...base, platform: "example", name: "Example", counting: "utf16",
      limits: { ...base.limits, base: 100, premium: null, links: 1 } })
    try {
      setNetworksCatalog(catalog)
      expect(postLength("example", "👍")).toBe(2)
      expect(multipartTextError(en, { platform: "example" }, parts("https://a.com www.b.com")))
        .toBe("Example allows at most 1 link in part 1")
      setNetworksCatalog(null)
      expect(postLength("x", "https://example.com")).toBe(23)
      expect(postLength("linkedin", "👍")).toBe(2)
      expect(postLength("bluesky", "👩‍👧‍👧")).toBe(1)
    } finally {
      setNetworksCatalog(previous)
    }
  })
})
