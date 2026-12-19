/**
 * One predicate decides whether an account may be auto-published on a schedule.
 * Getting it wrong in either direction is expensive: too strict and a working
 * account silently disappears from the scheduler; too lax and Postory queues a
 * publish it cannot perform, which fails hours later with the user asleep.
 *
 * Reminder-mode delivery deliberately ignores this — it only raises a
 * notification, so it needs no platform credentials.
 */
import { describe, expect, test } from "vitest"

import { makeConnector, makeXConnector } from "@/test/factories"
import type { ConnectorResponse } from "@/types/connector"

import { countHashtags, hashtagLimit, isPublishableNetwork, mediaMaxPerPart, setNetworksCatalog, studioMediaMax } from "@/lib/networkLimits"
import { networksCatalog, networksCatalogWithout } from "@/test/factories/networks"

import { eligibleMultiPublishConnectors, requiresReconnectForAutoPublish } from "./scheduleAccountAvailability"

describe("requiresReconnectForAutoPublish", () => {
  test("an X account still on OAuth 1.0a needs a reconnect even though its token reads valid", () => {
    // The OAuth2 migration flag is independent of token_status: the 1.0a token is
    // technically live, but every v2 write 409s until the user reconnects.
    expect(
      requiresReconnectForAutoPublish(
        makeXConnector({ requires_reauth: true, token_status: "valid" }),
      ),
    ).toBe(true)
  })

  test("an expired token needs a reconnect", () => {
    expect(
      requiresReconnectForAutoPublish(
        makeConnector({ requires_reauth: false, token_status: "expired" }),
      ),
    ).toBe(true)
  })

  test("a failed refresh needs a reconnect", () => {
    expect(
      requiresReconnectForAutoPublish(
        makeConnector({ requires_reauth: false, token_status: "refresh_failed" }),
      ),
    ).toBe(true)
  })

  test("a healthy account is auto-publishable", () => {
    expect(
      requiresReconnectForAutoPublish(
        makeConnector({ requires_reauth: false, token_status: "valid" }),
      ),
    ).toBe(false)
  })

  test.each([
    ["null", null],
    ["undefined", undefined],
    ["an empty string", ""],
  ])(
    "a token_status of %s is treated as usable — an unknown status must not hide a working account",
    (_label, tokenStatus) => {
      expect(
        requiresReconnectForAutoPublish(
          makeConnector({
            requires_reauth: false,
            token_status: tokenStatus as ConnectorResponse["token_status"],
          }),
        ),
      ).toBe(false)
    },
  )

  test("an absent requires_reauth falls through to the token check rather than short-circuiting", () => {
    const noFlag = makeConnector({ token_status: "expired" })
    delete (noFlag as Partial<ConnectorResponse>).requires_reauth

    expect(requiresReconnectForAutoPublish(noFlag)).toBe(true)

    const healthyNoFlag = makeConnector({ token_status: "valid" })
    delete (healthyNoFlag as Partial<ConnectorResponse>).requires_reauth

    expect(requiresReconnectForAutoPublish(healthyNoFlag)).toBe(false)
  })

  test("only the literal true triggers the reauth branch, so a truthy-ish value cannot leak in", () => {
    expect(
      requiresReconnectForAutoPublish(
        makeConnector({
          requires_reauth: "yes" as unknown as boolean,
          token_status: "valid",
        }),
      ),
    ).toBe(false)
  })
})

describe("eligibleMultiPublishConnectors — from the user's catalog, no network list in code", () => {
  const ig = makeConnector({ id: "ig", platform: "instagram" })
  const fb = makeConnector({ id: "fb", platform: "facebook" })
  const x = makeXConnector({ id: "x" })

  test("Instagram and a Facebook Page take Publish now for whom the catalog lists them", () => {
    setNetworksCatalog(networksCatalog())
    expect(eligibleMultiPublishConnectors([x, ig, fb]).map((c) => c.id)).toEqual(["x", "ig", "fb"])
  })

  test("a preview network missing from the user's catalog (no access) takes none", () => {
    setNetworksCatalog(networksCatalogWithout("instagram", "facebook"))
    expect(eligibleMultiPublishConnectors([x, ig, fb]).map((c) => c.id)).toEqual(["x"])
  })

  test("a plan-suspended account takes none", () => {
    expect(eligibleMultiPublishConnectors([makeXConnector({ suspended: true })])).toEqual([])
  })
})

describe("isPublishableNetwork", () => {
  test("a paused network takes no new post; before the catalog every connected one counts", () => {
    const catalog = networksCatalog()
    catalog.networks = catalog.networks.map((n) => n.platform === "bluesky" ? { ...n, paused: true } : n)
    setNetworksCatalog(catalog)
    expect(isPublishableNetwork("bluesky")).toBe(false)
    expect(isPublishableNetwork("x")).toBe(true)
    setNetworksCatalog(null)
    expect(isPublishableNetwork("instagram")).toBe(true)
  })
})

describe("composer limits from the catalog", () => {
  test("the media ceiling follows each account's chosen post type", () => {
    setNetworksCatalog(networksCatalog())
    expect(mediaMaxPerPart(["instagram"], ["carousel"])).toBe(20)
    expect(mediaMaxPerPart(["instagram"], ["post"])).toBe(1)
    // None chosen: 2+ items make a carousel (catalog `auto_post_types`, S7-T10).
    expect(mediaMaxPerPart(["instagram"])).toBe(20)
    expect(mediaMaxPerPart(["facebook"])).toBe(10)
    expect(mediaMaxPerPart(["instagram", "bluesky"], ["carousel"])).toBe(4)
    expect(mediaMaxPerPart(["facebook"], ["post"])).toBe(10)
  })

  test("a Studio card's media cap is its networks' own, the strictest", () => {
    setNetworksCatalog(networksCatalog())
    // No post type on the card: Instagram's 2–20 items go out as a carousel.
    expect(studioMediaMax(["instagram"])).toBe(20)
    expect(studioMediaMax(["instagram", "bluesky"])).toBe(4)
    expect(studioMediaMax([null])).toBe(10)
  })

  test("hashtags are counted as the backend counts them, against the catalog's cap", () => {
    setNetworksCatalog(networksCatalog())
    expect(hashtagLimit("instagram")).toBe(30)
    expect(hashtagLimit("x")).toBeNull()
    expect(countHashtags("#a #b c#d #é_1 #a#b")).toBe(4)
    expect(countHashtags(Array.from({ length: 31 }, (_, i) => `#t${i}`).join(" "))).toBe(31)
  })
})
