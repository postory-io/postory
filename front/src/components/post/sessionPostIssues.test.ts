/**
 * The chat card lists what holds its Queue as
 * the composer's footer does — its rows, its words — each naming the fix.
 */
import { createIntl } from "react-intl"
import { afterEach, describe, expect, it, vi } from "vitest"
import enMessages from "@/locales/en.json"
import { setNetworksCatalog, type NetworkDescriptor } from "@/lib/networkLimits"
import { networksCatalog } from "@/test/factories/networks"
import type { ConnectorResponse } from "@/types/connector"
import { DEFAULT_PLATFORM_SETTINGS } from "./useComposerPlatformSettings"
import { focusCardField, sessionPostIssues, type SessionPostIssuesInput } from "./sessionPostIssues"

const en = createIntl({ locale: "en", messages: enMessages })
const conn = (id: string, platform: string, handle: string, over: Partial<ConnectorResponse> = {}) =>
  ({ id, platform, platform_username: handle, token_status: "valid", ...over }) as ConnectorResponse
const X = conn("x1", "x", "me_x")
const THREADS = conn("t1", "threads", "me_th")
const BSKY = conn("b1", "bluesky", "me.bsky.social")
const CLIP = conn("c1", "clipsy", "me_clip")

function input(over: Partial<SessionPostIssuesInput> = {}): SessionPostIssuesInput {
  const shared = over.sharedParts ?? ["Hello"]
  return {
    intl: en, connectors: [X, THREADS],
    textsFor: (connector) => over.partsOverrides?.[connector.id] ?? (over.contentOverrides?.[connector.id] !== undefined ? [over.contentOverrides[connector.id]] : shared),
    sharedParts: shared, partsOverrides: {}, contentOverrides: {},
    settingsFor: () => DEFAULT_PLATFORM_SETTINGS, settingsContextFor: () => ({ isThread: false, hasMedia: false }),
    media: { images: 0, videos: 0 }, ...over,
  }
}

/** A network known only from its catalog: a video it needs, a privacy level the user must pick (no default). */
function clipsy(): NetworkDescriptor {
  const base = networksCatalog().networks.find((network) => network.platform === "threads")!
  return {
    ...base, platform: "clipsy", label: "Clipsy", name: "Clipsy", order: 90, thread_mode: "none",
    post_types: [{
      id: "video", label: "Video", max_items: 1, media_kinds: ["video"], media_required: true, title_field: null,
      min_items: 0, caption: true, comments: true, frame: "auto", image_aspect: null,
    }],
    settings_schema: {
      title: "ClipsySettings", type: "object", additionalProperties: false, required: ["privacy_level"],
      properties: {
        privacy_level: { title: "Privacy Level", type: "string", enum: ["PUBLIC", "SELF_ONLY"], "x-postory-no-default": true },
      },
    },
  }
}

/** A catalog network made from Threads' descriptor, as `/api/networks` describes it (the frozen catalog lacks it). */
function catalogNetwork(platform: string, label: string, postType: NetworkDescriptor["post_types"][number], properties: Record<string, unknown>): NetworkDescriptor {
  const base = networksCatalog().networks.find((network) => network.platform === "threads")!
  return {
    ...base, platform, label, name: label, order: 95, thread_mode: "none", post_types: [postType],
    settings_schema: { title: `${label}Settings`, type: "object", additionalProperties: false, properties },
  }
}
const choice = (title: string, extra: Record<string, unknown> = {}) => ({ title, "x-postory-no-default": true, ...extra })
const mediaType = (id: string, kinds: ("image" | "video")[]) => ({
  id, label: id, max_items: 1, media_kinds: kinds, media_required: true, title_field: null,
  min_items: 0, caption: true, comments: true, frame: "auto" as const, image_aspect: null,
})

/** The browser's verdict: each blocked account and the kinds it is blocked for. */
function verdict(issues: ReturnType<typeof sessionPostIssues>): Record<string, string[]> {
  const out: Record<string, string[]> = {}
  for (const issue of issues) (out[issue.accountId ?? "none"] ??= []).push(issue.fix.kind)
  return Object.fromEntries(Object.entries(out).map(([id, kinds]) => [id, [...new Set(kinds)].sort()]))
}

afterEach(() => {
  vi.useRealTimers()
  setNetworksCatalog(networksCatalog())
})

describe("sessionPostIssues", () => {
  it("no channel ticked: one row, Pick a channel, to the account picker", () => {
    expect(sessionPostIssues(input({ connectors: [] }))).toEqual([
      { key: "accounts:none", message: "Pick a channel", accountId: null, fix: { kind: "accounts" } },
    ])
  })

  it("nothing in the way: no rows", () => {
    expect(sessionPostIssues(input())).toEqual([])
  })

  it("text past each account's limit, in the composer's words: the shared text's fix on All, an own version's on its tab", () => {
    const long = "word ".repeat(120).trim() // 599: past Threads' 500 and Bluesky's 300
    const issues = sessionPostIssues(input({
      connectors: [X, THREADS, BSKY], sharedParts: [long], contentOverrides: { b1: long },
    }))
    expect(issues).toEqual([
      { key: "target:t1", message: "Threads @me_th: Part 1 exceeds the 500 character limit", accountId: "t1", fix: { kind: "text", accountId: null } },
      { key: "target:b1", message: "Bluesky @me.bsky.social: Part 1 exceeds the 300 character limit", accountId: "b1", fix: { kind: "text", accountId: "b1" } },
    ])
  })

  it("a channel that needs a reconnect: its row offers it", () => {
    const issues = sessionPostIssues(input({ connectors: [X, conn("t1", "threads", "me_th", { token_status: "expired" })] }))
    expect(issues).toEqual([{
      key: "reconnect:t1", message: "Threads @me_th: Reconnect to auto-publish (a reminder still works)",
      reconnect: true, accountId: "t1", fix: { kind: "reconnect", accountId: "t1" },
    }])
  })

  it("a setting the network needs and the media it needs, each to its fix", () => {
    const catalog = networksCatalog()
    catalog.networks.push(clipsy())
    setNetworksCatalog(catalog)
    expect(sessionPostIssues(input({ connectors: [X, CLIP] }))).toEqual([
      { key: "setting:c1", message: "Clipsy @me_clip: choose Privacy Level in its settings", accountId: "c1", fix: { kind: "settings", accountId: "c1" } },
      { key: "media:c1", message: "Clipsy @me_clip: Needs a video", accountId: "c1", fix: { kind: "media", accountId: "c1" } },
    ])
    // Picked and attached: nothing left.
    expect(sessionPostIssues(input({
      connectors: [X, CLIP], settingsFor: (id) => (id === "c1" ? { ...DEFAULT_PLATFORM_SETTINGS, networkSettings: { privacy_level: "PUBLIC" } } : DEFAULT_PLATFORM_SETTINGS), media: { images: 0, videos: 1 },
    }))).toEqual([])
  })

  it("a video Threads refuses holds the Threads account alone, to the media (366.7 s)", () => {
    const video = { id: "m1", mediaType: "video", mimeType: "video/mp4", fileSize: 10, fileName: "v.mp4", status: "uploaded",
      position: 0, uploadedAt: null, expiresAt: null, durationSeconds: 366.7, width: 640, frameRate: 30, publicUrl: "" } as const
    const issues = sessionPostIssues(input({ media: { images: 0, videos: 1 }, mediaItems: [video] }))
    expect(issues).toEqual([{
      key: "video:t1", message: "Threads @me_th: Threads doesn't accept videos longer than 5 minutes",
      accountId: "t1", fix: { kind: "media", accountId: "t1" },
    }])
    expect(sessionPostIssues(input({ media: { images: 0, videos: 1 }, mediaItems: [{ ...video, durationSeconds: 120 }] }))).toEqual([])
  })

  it("an empty part of the shared thread is said once, on All; Instagram's photo with no words is none", () => {
    expect(sessionPostIssues(input({ sharedParts: ["One", ""] })).map((issue) => [issue.message, issue.fix])).toEqual([
      ["All channels: Part 2 needs text", { kind: "text", accountId: null, part: 2 }],
    ])
    setNetworksCatalog(networksCatalog())
    const IG = conn("i1", "instagram", "me_ig")
    expect(sessionPostIssues(input({ connectors: [IG], sharedParts: [""], media: { images: 1, videos: 0 } }))).toEqual([])
    expect(sessionPostIssues(input({ connectors: [IG], sharedParts: ["Words"] })).map((issue) => issue.message)).toEqual([
      "Instagram @me_ig: Needs a photo or video",
    ])
    // TikTok with no type picked takes either; a picked video, a video alone.
    const TT = conn("k1", "tiktok", "me_tt")
    const needs = (postType?: string) => sessionPostIssues(input({
      connectors: [TT], sharedParts: ["Words"], settingsFor: () => ({ ...DEFAULT_PLATFORM_SETTINGS, networkSettings: { post_type: postType } }),
    })).map((issue) => issue.message)
    expect(needs()).toContain("TikTok @me_tt: Needs a photo or video")
    expect(needs("video")).toContain("TikTok @me_tt: Needs a video")
  })

  it("the D9 case table: the same accounts blocked for the same kinds as the server's (back test_card_issues)", () => {
    const catalog = networksCatalog()
    catalog.networks.push(
      catalogNetwork("youtube", "YouTube", mediaType("video", ["video", "image"]), {
        title: choice("Title", { type: "string" }), privacy_status: choice("Privacy", { type: "string", enum: ["private", "public", "unlisted"] }),
        made_for_kids: choice("Made for kids", { type: "boolean" }),
      }),
      catalogNetwork("pinterest", "Pinterest", mediaType("pin", ["image", "video"]), { board_id: choice("Board", { type: "string" }) }),
    )
    setNetworksCatalog(catalog)
    const long = "word ".repeat(70).trim() // 349: past Bluesky's 300, inside Threads' 500
    const YT = conn("y1", "youtube", "me_yt")
    const PIN = conn("p1", "pinterest", "me_pin")
    const IG = conn("i1", "instagram", "me_ig")
    const ghost = (id: string) => (id === "t1" ? { ...DEFAULT_PLATFORM_SETTINGS, networkSettings: { is_ghost: true } } : DEFAULT_PLATFORM_SETTINGS)
    const cases: [string, Partial<SessionPostIssuesInput>, Record<string, string[]>][] = [
      ["an over-limit version", { connectors: [X, BSKY], sharedParts: [long] }, { b1: ["text"] }],
      ["a YouTube draft missing title, privacy and made-for-kids", { connectors: [YT] }, { y1: ["media", "settings"] }],
      ["a Pinterest board", { connectors: [PIN] }, { p1: ["media", "settings"] }],
      // The named exception (D9): the browser greys the ghost switch on a thread; the server refuses it as settings.
      ["ghost on a thread", { connectors: [THREADS], sharedParts: ["One", "Two"], settingsFor: ghost, settingsContextFor: () => ({ isThread: true, hasMedia: false }) }, {}],
      ["Instagram with no media", { connectors: [IG] }, { i1: ["media"] }],
      ["a reconnect", { connectors: [X, conn("t2", "threads", "old_th", { token_status: "expired" })] }, { t2: ["reconnect"] }],
      ["no channel", { connectors: [] }, { none: ["accounts"] }],
    ]
    for (const [name, over, expected] of cases) expect(verdict(sessionPostIssues(input(over))), name).toEqual(expected)
  })

  it("a part's row puts the cursor in that part, not part 1", async () => {
    const card = document.createElement("div")
    card.innerHTML = '<div data-testid="thread-part"><textarea id="p1"></textarea></div><div data-testid="thread-part"><textarea id="p2"></textarea></div>'
    document.body.appendChild(card)
    vi.useFakeTimers()
    focusCardField(card, "text", 2)
    await vi.advanceTimersByTimeAsync(100)
    expect(document.activeElement?.id).toBe("p2")
    card.remove()
  })

  it("a collapsed thread's part row opens the editor, then puts the cursor in that part", async () => {
    const card = document.createElement("div")
    card.innerHTML = '<div data-testid="network-post-card" role="button"></div>'
    const preview = card.firstElementChild as HTMLElement
    preview.addEventListener("click", () => {
      card.insertAdjacentHTML("beforeend", '<div data-testid="thread-part"><textarea id="q1"></textarea></div><div data-testid="thread-part"><textarea id="q2"></textarea></div>')
    })
    document.body.appendChild(card)
    vi.useFakeTimers()
    focusCardField(card, "text", 2)
    await vi.advanceTimersByTimeAsync(200)
    expect(document.activeElement?.id).toBe("q2")
    card.remove()
  })
})
