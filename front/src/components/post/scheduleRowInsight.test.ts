/**
 * The rules a card and the Scheduled tab read off a post's delivery rows.
 *
 * Every case here is one a user reaches by cancelling one account's delivery,
 * losing a token, pausing a plan, or writing a per-account version — states
 * where the card used to say something that was not true.
 */
import { describe, expect, test } from "vitest"

import {
  makeBlueskyConnector,
  makeConnector,
  makePost,
  makeScheduledPost,
  makeThreadPost,
  makeXConnector,
  pausedConnector,
  reauthConnector,
  suspendedConnector,
} from "@/test/factories"
import { backendIso } from "@/test/support/time"

import {
  claimsDeliverySlot,
  customizedConnectionIds,
  effectivePartsFor,
  firstPartOverride,
  groupingInstantMs,
  guardFirstPartFor,
  hasInFlightDelivery,
  isInFlightRow,
  liveDeliveryRows,
  partCountFor,
  partsOverrideFor,
  platformLabel,
  rowHoldReason,
  versionAccountHandles,
} from "./scheduleRowInsight"

const YESTERDAY = "2026-07-14T09:00:00Z"
const TODAY = "2026-07-15T09:00:00Z"
const TOMORROW = "2026-07-16T09:00:00Z"

const at = (iso: string) => new Date(iso).getTime()

describe("liveDeliveryRows", () => {
  test("keeps only rows that can still deliver or still need the user", () => {
    const rows = [
      makeScheduledPost({ status: "pending" }),
      makeScheduledPost({ status: "publishing" }),
      makeScheduledPost({ status: "failed" }),
      makeScheduledPost({ status: "reminded" }),
      makeScheduledPost({ status: "cancelled" }),
      makeScheduledPost({ status: "skipped" }),
      makeScheduledPost({ status: "published" }),
    ]
    expect(liveDeliveryRows(rows).map((r) => r.status)).toEqual([
      "pending",
      "publishing",
      "failed",
      "reminded",
    ])
  })
})

describe("groupingInstantMs", () => {
  test("a cancelled row on a past day does not pull the card off its live day", () => {
    const rows = [
      makeScheduledPost({ status: "cancelled", scheduledAt: YESTERDAY }),
      makeScheduledPost({ status: "pending", scheduledAt: TOMORROW }),
    ]
    expect(groupingInstantMs(rows)).toBe(at(TOMORROW))
  })

  test("a failed row is used only when nothing is still going to fire", () => {
    const failedYesterday = makeScheduledPost({ status: "failed", scheduledAt: YESTERDAY })
    expect(groupingInstantMs([failedYesterday])).toBe(at(YESTERDAY))
    expect(
      groupingInstantMs([
        failedYesterday,
        makeScheduledPost({ status: "reminded", scheduledAt: TODAY }),
      ]),
    ).toBe(at(TODAY))
  })

  test("settled-only rows still place the card, and no rows means no answer", () => {
    expect(
      groupingInstantMs([makeScheduledPost({ status: "published", scheduledAt: YESTERDAY })]),
    ).toBe(at(YESTERDAY))
    expect(Number.isNaN(groupingInstantMs([]))).toBe(true)
  })

  test("the earliest of several live rows wins", () => {
    const rows = [
      makeScheduledPost({ status: "pending", scheduledAt: TOMORROW }),
      makeScheduledPost({ status: "pending", scheduledAt: TODAY }),
    ]
    expect(groupingInstantMs(rows)).toBe(at(TODAY))
  })
})

describe("platformLabel", () => {
  test("names each network by its catalog label; one neither the catalog nor PLATFORMS knows reads by its id", () => {
    expect(platformLabel("x")).toBe("X")
    expect(platformLabel("threads")).toBe("Threads")
    expect(platformLabel("bluesky")).toBe("Bluesky")
    expect(platformLabel("mastodon")).toBe("Mastodon")
    expect(platformLabel("myspace")).toBe("myspace")
    expect(platformLabel("instagram")).toBe("Instagram")
    expect(platformLabel(null)).toBe("account")
  })
})

describe("rowHoldReason", () => {
  test("a dead or legacy-auth token asks for a reconnect", () => {
    expect(rowHoldReason(makeConnector({ token_status: "expired" }))).toEqual({
      kind: "reconnect",
      href: "/settings/channels",
    })
    expect(rowHoldReason(reauthConnector())?.kind).toBe("reconnect")
  })

  test("plan pause and cap suspension read as held, not scheduled", () => {
    expect(rowHoldReason(suspendedConnector())?.kind).toBe("suspended")
    expect(rowHoldReason(pausedConnector())?.kind).toBe("paused")
  })

  test("a healthy connector (and an unknown one) holds nothing", () => {
    expect(rowHoldReason(makeXConnector())).toBeNull()
    expect(rowHoldReason(undefined)).toBeNull()
  })
})

describe("per-account copy", () => {
  const B = "conn-b"

  test("parts override wins over a text override and over the Original", () => {
    const post = makeThreadPost([{ content: "one" }, { content: "two" }], {
      perConnectionSettings: {
        [B]: { contentOverride: "ignored", partsOverride: ["b one", "b two"] },
      },
    })
    expect(effectivePartsFor(post, B)).toEqual(["b one", "b two"])
    expect(firstPartOverride(post, B)).toBe("b one")
    expect(partsOverrideFor(post, B)).toEqual(["b one", "b two"])
    expect(partCountFor(post, B)).toBe(2)
  })

  test("a text override is that account's one post, as the server sends it (effective_post_parts)", () => {
    const post = makeThreadPost([{ content: "one" }, { content: "two" }], {
      perConnectionSettings: { [B]: { contentOverride: "b one" } },
    })
    expect(effectivePartsFor(post, B)).toEqual(["b one"])
    expect(partsOverrideFor(post, B)).toBeNull()
    expect(partCountFor(post, B)).toBe(1)
  })

  test("a network that posts one part gets part 1 of the thread, its own version else", () => {
    const post = makeThreadPost([{ content: "one" }, { content: "two" }])
    expect(effectivePartsFor(post, B, "linkedin")).toEqual(["one"])
    expect(partCountFor(post, B, "linkedin")).toBe(1)
    expect(effectivePartsFor(post, B, "threads")).toEqual(["one", "two"])
    expect(effectivePartsFor(post, B, "facebook")).toEqual(["one", "two"])
    const own = makeThreadPost([{ content: "one" }, { content: "two" }], {
      perConnectionSettings: { [B]: { partsOverride: ["all as one"] } },
    })
    expect(effectivePartsFor(own, B, "linkedin")).toEqual(["all as one"])
  })

  test("no override, or no account, inherits the canonical post", () => {
    const post = makeThreadPost([{ content: "one" }, { content: "two" }])
    expect(effectivePartsFor(post, B)).toEqual(["one", "two"])
    expect(effectivePartsFor(post, null)).toEqual(["one", "two"])
    expect(firstPartOverride(post, null)).toBeNull()
  })

  test("a one-part override counts as customized", () => {
    const post = makePost({
      perConnectionSettings: {
        a: { partsOverride: ["a only"] },
        b: { contentOverride: "b text" },
        c: { topicTag: "tag" },
        d: { contentOverride: null, partsOverride: [] },
      },
    })
    expect(customizedConnectionIds(post).sort()).toEqual(["a", "b"])
  })

  test("version handles resolve through connectors and drop unknown ids", () => {
    const alice = makeXConnector({ id: "a", platform_username: "alice" })
    const bob = makeBlueskyConnector({ id: "b", platform_username: "bob" })
    const post = makePost({
      perConnectionSettings: {
        a: { contentOverride: "for alice" },
        b: { partsOverride: ["for bob"] },
        gone: { contentOverride: "for a disconnected account" },
      },
    })
    expect(versionAccountHandles(post, [alice, bob])).toEqual(["@alice", "@bob"])
    expect(versionAccountHandles(post, [])).toEqual([])
  })
})

describe("hasInFlightDelivery", () => {
  const now = at(TODAY)

  test("a publishing row keeps the page polling", () => {
    expect(hasInFlightDelivery([makeScheduledPost({ status: "publishing" })], now)).toBe(true)
  })

  test("an auto row that just came due polls; one still in the future does not", () => {
    const justDue = makeScheduledPost({
      status: "pending",
      mode: "auto",
      scheduledAt: backendIso(new Date(now - 30_000)),
    })
    const soon = makeScheduledPost({
      status: "pending",
      mode: "auto",
      scheduledAt: backendIso(new Date(now + 60_000)),
    })
    expect(hasInFlightDelivery([justDue], now)).toBe(true)
    expect(hasInFlightDelivery([soon], now)).toBe(false)
  })

  test("long-overdue, reminder-mode and settled rows never poll", () => {
    const longOverdue = makeScheduledPost({
      status: "pending",
      mode: "auto",
      scheduledAt: backendIso(new Date(now - 10 * 60_000)),
    })
    const reminderDue = makeScheduledPost({
      status: "pending",
      mode: "reminder",
      scheduledAt: backendIso(new Date(now - 30_000)),
    })
    expect(hasInFlightDelivery([longOverdue], now)).toBe(false)
    expect(hasInFlightDelivery([reminderDue], now)).toBe(false)
    expect(hasInFlightDelivery([makeScheduledPost({ status: "failed" })], now)).toBe(false)
    expect(hasInFlightDelivery([], now)).toBe(false)
  })
})

describe("guardFirstPartFor — the text the X-link guard must read", () => {
  const alice = makeXConnector({ id: "conn-a", platform_username: "alice" })
  const bob = makeXConnector({ id: "conn-b", platform_username: "bob" })

  test("a target with no version of its own gets the canonical part 1, not the card's", () => {
    // The card is showing @alice's link-free override; @bob publishes the
    // canonical text, which still has the link. Reading the card's text here
    // published a link in tweet 1 with no warning.
    const post = makePost({
      content: "the original with https://example.com",
      perConnectionSettings: { [alice.id]: { contentOverride: "alice, no link" } },
    })
    expect(
      guardFirstPartFor({
        post,
        targetConnectionId: bob.id,
        cardEditsConnectionId: alice.id,
        onScreenFirstPart: "alice, no link",
      }),
    ).toBe("the original with https://example.com")
  })

  test("the mirror case: a clean canonical post is not blocked by the shown version's link", () => {
    const post = makePost({
      content: "clean original",
      perConnectionSettings: { [alice.id]: { contentOverride: "alice https://example.com" } },
    })
    expect(
      guardFirstPartFor({
        post,
        targetConnectionId: bob.id,
        cardEditsConnectionId: alice.id,
        onScreenFirstPart: "alice https://example.com",
      }),
    ).toBe("clean original")
  })

  test("the target's own parts override wins over everything on screen", () => {
    const post = makePost({
      content: "original",
      perConnectionSettings: { [bob.id]: { partsOverride: ["bob part 1", "bob part 2"] } },
    })
    expect(
      guardFirstPartFor({
        post,
        targetConnectionId: bob.id,
        cardEditsConnectionId: null,
        onScreenFirstPart: "typed but not saved",
      }),
    ).toBe("bob part 1")
  })

  test("unsaved on-screen text still counts when it IS the field the target publishes", () => {
    const own = makePost({ content: "original" })
    // Card locked to @alice's version, publishing to @alice.
    expect(
      guardFirstPartFor({
        post: makePost({
          content: "original",
          perConnectionSettings: { [alice.id]: { contentOverride: "saved alice" } },
        }),
        targetConnectionId: alice.id,
        cardEditsConnectionId: alice.id,
        onScreenFirstPart: "typed alice",
      }),
    ).toBe("typed alice")
    // Card editing the Original, target inherits the Original.
    expect(
      guardFirstPartFor({
        post: own,
        targetConnectionId: bob.id,
        cardEditsConnectionId: null,
        onScreenFirstPart: "typed original",
      }),
    ).toBe("typed original")
  })
})

describe("isInFlightRow", () => {
  const now = at(TODAY)

  test("publishing and just-due auto rows are in flight; nothing else is", () => {
    expect(isInFlightRow(makeScheduledPost({ status: "publishing" }), now)).toBe(true)
    expect(
      isInFlightRow(
        makeScheduledPost({
          status: "pending",
          mode: "auto",
          scheduledAt: backendIso(new Date(now - 30_000)),
        }),
        now,
      ),
    ).toBe(true)
    expect(isInFlightRow(makeScheduledPost({ status: "published" }), now)).toBe(false)
    expect(isInFlightRow(makeScheduledPost({ status: "failed" }), now)).toBe(false)
  })
})

/**
 * The FE mirror of `back/app/services/publish/claims.py`. Getting the reminder
 * case wrong breaks "Remind to post" outright: the publish the reminder asks for
 * would be the one refused.
 */
describe("claimsDeliverySlot", () => {
  test("a queued AUTO row claims the slot — a second publish there is a 409", () => {
    expect(
      claimsDeliverySlot(makeScheduledPost({ status: "pending", mode: "auto" })),
    ).toBe(true)
  })

  test("a queued REMINDER row does not — it never sends by itself", () => {
    expect(
      claimsDeliverySlot(makeScheduledPost({ status: "pending", mode: "reminder" })),
    ).toBe(false)
    expect(
      claimsDeliverySlot(makeScheduledPost({ status: "reminded", mode: "reminder" })),
    ).toBe(false)
  })

  test("a publishing row claims it in EITHER mode — it is at the platform now", () => {
    for (const mode of ["auto", "reminder"] as const) {
      expect(claimsDeliverySlot(makeScheduledPost({ status: "publishing", mode }))).toBe(
        true,
      )
    }
  })

  test("a settled or failed row claims nothing", () => {
    for (const status of ["published", "failed", "cancelled", "skipped"] as const) {
      expect(claimsDeliverySlot(makeScheduledPost({ status }))).toBe(false)
    }
  })
})
