import { createIntl } from "react-intl"
import { afterEach, describe, expect, it, vi } from "vitest"
import enMessages from "@/locales/en.json"
import type { ConnectorResponse } from "@/types/connector"
import type { ScheduledPost } from "@/types/scheduled-post"
import { describeInTz } from "@/test/support/time"
import { composerIssues, focusIssue, type ComposerIssuesInput } from "./composerIssues"

const en = createIntl({ locale: "en", messages: enMessages })
const conn = (id: string, platform: string, handle: string, over: Partial<ConnectorResponse> = {}) =>
  ({ id, platform, platform_username: handle, token_status: "valid", ...over }) as ConnectorResponse
const X = conn("x1", "x", "me_x")
const BSKY = conn("b1", "bluesky", "me.bsky.social")
const parts = (...texts: string[]) => texts.map((content) => ({ content, mediaIds: [] }))
const NOW = new Date("2026-11-15T10:00:00")

function input(over: Partial<ComposerIssuesInput> = {}): ComposerIssuesInput {
  return {
    intl: en, connectors: [X, BSKY], canonicalParts: parts("Hello"), partsOverrides: {}, contentOverrides: {},
    publishIds: new Set(), publishErrors: {}, publishParts: {},
    scheduleIds: new Set(["x1", "b1"]), scheduleErrors: {}, scheduleParts: {},
    schedules: { x1: { date: "2026-11-16", time: "09:00" }, b1: { date: "2026-11-16", time: "09:00" } },
    existingRows: {}, modeFor: () => "auto", conflictingRows: 0, now: NOW, ...over,
  }
}

describe("composerIssues: every reason the post can't go out, for the footer's list", () => {
  it("names the network, account and part of a channel's own version, and focuses that part", () => {
    const issues = composerIssues(input({
      partsOverrides: { b1: parts("Bluesky cut", "Two") },
      scheduleErrors: { b1: "Part 2 is over the limit" },
      scheduleParts: { b1: 2 },
    }))
    expect(issues).toEqual([{
      key: "target:b1",
      message: "Bluesky @me.bsky.social: Part 2 is over the limit",
      focus: { kind: "part", target: "b1", part: 2 },
    }])
  })

  it("a shared version's problem is the shared text's to fix", () => {
    const [issue] = composerIssues(input({ scheduleErrors: { x1: "Part 1 exceeds the 280 character limit" }, scheduleParts: { x1: 1 } }))
    expect(issue.focus).toEqual({ kind: "part", target: "shared", part: 1 })
    expect(issue.message).toBe("X @me_x: Part 1 exceeds the 280 character limit")
  })

  it("lists all of them at once, not only the first", () => {
    const issues = composerIssues(input({
      canonicalParts: parts("One", ""),
      scheduleErrors: { x1: "Too long" },
      schedules: { x1: { date: "2026-11-16", time: "09:00" }, b1: { date: "2026-11-15", time: "09:00" } },
    }))
    expect(issues.map((issue) => issue.key)).toEqual(["target:x1", "shared:empty", "time:b1"])
    expect(issues[2]).toMatchObject({ message: "Bluesky @me.bsky.social: Pick a time in the future", focus: { kind: "time", connectionId: "b1" } })
  })

  it("one empty part of the shared text is one issue, not one per account that uses it (D12a)", () => {
    const LINKED = conn("l1", "linkedin", "me_li")
    const issues = composerIssues(input({
      connectors: [X, BSKY, LINKED],
      canonicalParts: parts("One", "Two", ""),
      // Each account on the shared text fails on the same empty part…
      scheduleIds: new Set(["x1", "b1", "l1"]),
      scheduleErrors: { x1: "Part 3 needs text", b1: "Part 3 needs text", l1: "Part 2 is over the limit" },
      scheduleParts: { x1: 3, b1: 3, l1: 2 },
      schedules: {
        x1: { date: "2026-11-16", time: "09:00" }, b1: { date: "2026-11-16", time: "09:00" },
        l1: { date: "2026-11-16", time: "09:00" },
      },
    }))
    // …said once for All channels; another part's problem is still its own line.
    expect(issues.map((issue) => issue.key)).toEqual(["target:l1", "shared:empty"])
    expect(issues[1].message).toBe("All channels: Part 3 needs text")
  })

  it("an account with its own version has its own empty-part issue, once, beside the shared one", () => {
    const issues = composerIssues(input({
      canonicalParts: parts("One", ""),
      partsOverrides: { b1: parts("Own", "") },
      scheduleErrors: { x1: "Part 2 needs text", b1: "Part 2 needs text" },
      scheduleParts: { x1: 2, b1: 2 },
    }))
    expect(issues.map((issue) => issue.key)).toEqual(["shared:empty", "empty:b1"])
  })

  it("a channel that needs a reconnect blocks auto-publish, never a reminder or a delivery already out", () => {
    const expired = conn("x1", "x", "me_x", { token_status: "expired" })
    const issues = composerIssues(input({ connectors: [expired, BSKY] }))
    expect(issues).toEqual([expect.objectContaining({ key: "reconnect:x1", reconnect: true, focus: { kind: "channel", connectionId: "x1" } })])
    expect(composerIssues(input({ connectors: [expired, BSKY], modeFor: () => "reminder" }))).toEqual([])
    const published = { x1: { id: "r1", socialConnectionId: "x1", status: "published", scheduledAt: new Date("2026-11-16T09:00:00").toISOString() } as ScheduledPost }
    expect(composerIssues(input({ connectors: [expired, BSKY], existingRows: published }))).toEqual([])
  })

  it("a pending delivery on a channel that needs a reconnect, left as it is, blocks nothing; re-timing it does", () => {
    const expired = conn("x1", "x", "me_x", { token_status: "expired" })
    const pending = { x1: { id: "r1", socialConnectionId: "x1", status: "pending", mode: "auto", scheduledAt: new Date("2026-11-16T09:00:00").toISOString() } as ScheduledPost }
    expect(composerIssues(input({ connectors: [expired, BSKY], existingRows: pending }))).toEqual([])
    const retimed = { ...input().schedules, x1: { date: "2026-11-16", time: "10:00" } }
    expect(composerIssues(input({ connectors: [expired, BSKY], existingRows: pending, schedules: retimed })).map((issue) => issue.key))
      .toEqual(["reconnect:x1"])
  })

  it("ignores a shared comment on an account that cannot receive it", () => {
    const noComment = { ...BSKY, capability_states: { first_comment: "unsupported" as const } }
    expect(composerIssues(input({ connectors: [X, noComment], firstComment: "a".repeat(301) }))).toEqual([])
  })

  it("a missing time and rows in conflict send the user to the date", () => {
    expect(composerIssues(input({ scheduleIds: new Set(["b1"]), schedules: { b1: { date: "", time: "" } } }))).toEqual([{
      key: "time:b1", message: "Bluesky @me.bsky.social: Pick a date and time", focus: { kind: "time", connectionId: "b1" },
    }])
    expect(composerIssues(input({ conflictingRows: 2 }))).toEqual([expect.objectContaining({ key: "conflicts", focus: { kind: "time" } })])
  })

  it("says nothing over an empty editor, or when nothing is wrong", () => {
    expect(composerIssues(input({ canonicalParts: parts("") }))).toEqual([])
    expect(composerIssues(input())).toEqual([])
  })

  it("names a Facebook Page bare: its network has no handle prefix", async () => {
    const { setNetworksCatalog } = await import("@/lib/networkLimits")
    const { networksCatalog } = await import("@/test/factories/networks")
    setNetworksCatalog(networksCatalog())
    const FB = conn("f1", "facebook", "t104_fb")
    const issues = composerIssues(input({
      connectors: [X, FB],
      scheduleIds: new Set(["x1", "f1"]),
      schedules: { x1: { date: "2026-11-16", time: "09:00" }, f1: { date: "2026-11-16", time: "09:00" } },
      scheduleErrors: { f1: "Too long", x1: "Too long" },
    }))
    expect(issues.map((issue) => issue.message)).toEqual(expect.arrayContaining([
      "Facebook t104_fb: Too long",
      "X @me_x: Too long",
    ]))
  })
})

describe("composerIssues: what a network asks for", () => {
  it("sends a missing setting to the channel's settings and missing media to the media menu, by the channel's name", () => {
    const server = { ...conn("d1", "discord", ""), platform_username: null, platform_display_name: "Cafe server" } as unknown as ConnectorResponse
    const at = { date: "2026-11-16", time: "09:00" }
    const issues = composerIssues(input({
      connectors: [server, X], scheduleIds: new Set(["d1", "x1"]), schedules: { d1: at, x1: at },
      scheduleErrors: { d1: "choose Channel in its settings", x1: "Needs a video" },
      scheduleCodes: { d1: "network_setting", x1: "network_media" },
    }))
    expect(issues.map(({ message, focus }) => [message, focus])).toEqual([
      ["Discord Cafe server: choose Channel in its settings", { kind: "settings", connectionId: "d1" }],
      ["X @me_x: Needs a video", { kind: "media", target: "shared" }],
    ])
  })
})

describe("focusIssue on a phone", () => {
  afterEach(() => { vi.useRealTimers(); document.body.innerHTML = "" })

  it("brings the editor back from Preview and focuses the field once it shows", async () => {
    // The phone shows Preview: the editor pane is laid out but hidden.
    document.body.innerHTML = `
      <div data-testid="composer-modal">
        <div data-composer-pane="editor" data-phone-hidden="true">
          <textarea data-composer-editor="single"></textarea>
        </div>
      </div>`
    const pane = document.querySelector<HTMLElement>('[data-composer-pane="editor"]')!
    const field = document.querySelector<HTMLElement>('[data-composer-editor="single"]')!
    field.scrollIntoView = vi.fn()
    const focused: boolean[] = []
    field.addEventListener("focus", () => focused.push(pane.hasAttribute("data-phone-hidden")))
    const showEditor = vi.fn(() => {
      // The switch renders a few frames later.
      setTimeout(() => pane.removeAttribute("data-phone-hidden"), 40)
    })

    vi.useFakeTimers()
    focusIssue({ kind: "part", target: "shared", part: 1 }, {
      activeCopyTarget: "shared", setActiveCopyTarget: vi.fn(), setSharedCopyPinned: vi.fn(),
      openWhen: vi.fn(), showEditor,
    })
    await vi.advanceTimersByTimeAsync(250)

    expect(showEditor).toHaveBeenCalled()
    expect(focused).toEqual([false])
  })
})

// The zone is the process's (`@/test/support/time`): run with `-e TZ=Europe/Berlin`.
describeInTz("Europe/Berlin")("composerIssues: a skipped local time", () => {
  it("blocks a time the clock skips on a spring-forward day, and no other", () => {
    // 2027-03-28 in Berlin: 02:00 → 03:00.
    const at = (time: string) => composerIssues(input({
      scheduleIds: new Set(["x1"]), schedules: { x1: { date: "2027-03-28", time } },
    })).map((issue) => issue.message)
    expect(at("02:30")).toEqual(["X @me_x: This time doesn't exist on Mar 28 — clocks move forward. Pick another time."])
    expect(at("03:30")).toEqual([])
    expect(at("01:30")).toEqual([])
  })
})

describe("composerIssues:", () => {

  it("an Auto-plug reply over an account's publish limit is an issue; over what it is written for is not", () => {
    const plugX = conn("x1", "x", "me_x", {
      text_limits: { limit: 280, publish_limit: 25000 },
      capability_states: { auto_plug_reply: "available" },
    } as Partial<ConnectorResponse>)
    const freeX = conn("x2", "x", "free_x", {
      text_limits: { limit: 280, publish_limit: 280 },
      capability_states: { auto_plug_reply: "available" },
    } as Partial<ConnectorResponse>)
    const issues = composerIssues(input({
      connectors: [plugX, freeX], scheduleIds: new Set(["x1", "x2"]),
      schedules: { x1: { date: "2026-11-16", time: "09:00" }, x2: { date: "2026-11-16", time: "09:00" } },
      autoPlugReply: "a".repeat(300),
    }))
    expect(issues).toEqual([{
      key: "plug:x2", message: "X @free_x: Auto-plug reply is 300 / 280 characters", focus: { kind: "plug" },
    }])
  })

  it("a pending repeat that ends before its first copy blocks Schedule", () => {
    const repeat = (until: string) => composerIssues(input({
      scheduleIds: new Set(["x1"]), schedules: { x1: { date: "2026-11-16", time: "09:00" } },
      pendingRepeat: { interval: "1w", until: new Date(until).toISOString() },
    })).map((issue) => issue.key)
    expect(repeat("2026-11-20T23:59:59")).toEqual(["repeat:until"])
    expect(repeat("2026-11-23T23:59:59")).toEqual([])
  })

  it("a pending repeat on a network that takes none blocks Schedule, and only there", () => {
    const keys = (platform: string, picked: string[]) => composerIssues(input({
      connectors: [conn("x1", "x", "acme"), conn("n1", platform, "chan")], scheduleIds: new Set(picked),
      schedules: Object.fromEntries(picked.map((id) => [id, { date: "2026-11-16", time: "09:00" }])),
      pendingRepeat: { interval: "1w", until: null },
    })).filter((issue) => issue.key === "repeat:network").map((issue) => issue.message)
    expect(keys("youtube", ["x1", "n1"])).toEqual(
      ["YouTube doesn't allow repeating posts. Turn the repeat off, or take that channel off this post."])
    expect(keys("youtube", ["x1"])).toEqual([])
    expect(keys("threads", ["x1", "n1"])).toEqual([])
  })

  it("a legacy X root-link error does not block scheduling", () => {
    const [issue] = composerIssues(input({
      scheduleIds: new Set(["x1"]), schedules: { x1: { date: "2026-11-16", time: "09:00" } },
      scheduleErrors: { x1: "Move links out of the main X post" }, scheduleParts: { x1: 1 },
      scheduleCodes: { x1: "x_link_in_main" },
    }))
    expect(issue).toBeUndefined()
  })
})
