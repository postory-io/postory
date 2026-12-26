import { renderHook } from "@testing-library/react"
import { createIntl } from "react-intl"
import { afterEach, beforeEach, describe, expect, it } from "vitest"
import { setNetworksCatalog } from "@/lib/networkLimits"
import { networksCatalog } from "@/test/factories/networks"
import { makePostMedia } from "@/test/factories/posts"
import { IntlWrapper } from "@/test/render/providers"
import enMessages from "@/locales/en.json"
import type { PartInput, Post, PostMedia } from "@/types/post"
import type { ConnectorResponse } from "@/types/connector"
import type { ComposerAssistantScopeStage } from "@/components/post/composerContext"
import { DEFAULT_PLATFORM_SETTINGS } from "@/components/post/useComposerPlatformSettings"
import { composerIssues } from "@/components/post/composerIssues"
import { useComposerValidation } from "./useComposerValidation"

/** An Instagram, Facebook or X post with
 *  uploaded media on part 1 may have no caption, as the server's `blank_root_allowed` judges it; later
 *  parts, text-only posts, answers and other networks still need words. */
const X = { id: "x-1", platform: "x", platform_username: "ann" } as ConnectorResponse
const IG = { id: "ig-1", platform: "instagram" } as ConnectorResponse
const FB = { id: "fb-1", platform: "facebook" } as ConnectorResponse
const BS = { id: "bs-1", platform: "bluesky", platform_username: "ann.bsky.social" } as ConnectorResponse
const enIntl = createIntl({ locale: "en", messages: enMessages })
const photo = makePostMedia({ id: "photo", mimeType: "image/jpeg" })
const pending = makePostMedia({ id: "pending", mimeType: "image/jpeg", status: "pending" })

function validate(opts: {
  ids: string[]
  thread?: PartInput[]
  own?: Record<string, PartInput[]>
  media?: PostMedia[]
  initialPost?: Partial<Post>
}) {
  const media = opts.media ?? [photo]
  const isThread = !!opts.thread
  const shared = opts.thread ?? [{ content: "", mediaIds: media.map((item) => item.id) }]
  const own = opts.own ?? {}
  const ctx = {
    connectors: [X, IG, FB, BS], newPostConnectionId: opts.ids[0], isThread,
    threadMedia: isThread ? media : [], newPostMedia: isThread ? [] : media, newPostUploads: [],
    selectedPublishAccounts: new Set(opts.ids), selectedScheduleAccounts: new Set<string>(),
    contentOverrides: {}, partsOverrides: own, activeCopyTarget: "shared",
    settingsForConnection: () => DEFAULT_PLATFORM_SETTINGS, lastPending: () => false, schedules: {}, existingRows: {},
    scheduleModeForAccount: () => "publish", postConnectionIds: new Set(opts.ids), variantConnectionIds: new Set(opts.ids),
    canonicalParts: () => shared, effectivePartsFor: (id: string) => own[id] ?? shared,
    firstComment: "", commentOverrides: {}, initialPost: opts.initialPost,
  } as unknown as ComposerAssistantScopeStage
  const result = renderHook(() => useComposerValidation(ctx), { wrapper: IntlWrapper }).result.current
  const issues = composerIssues({
    intl: enIntl, connectors: [X, IG, FB, BS], canonicalParts: shared, partsOverrides: own, contentOverrides: {},
    publishIds: new Set(opts.ids), publishErrors: result.publishTargetErrors, publishParts: result.publishTargetParts,
    scheduleIds: new Set(), scheduleErrors: {}, scheduleParts: {}, schedules: {}, existingRows: {},
    modeFor: () => "auto", conflictingRows: 0, blankRootCopies: result.blankRootCopies,
  })
  return { ...result, issues: issues.map((issue) => issue.message) }
}

describe("a captionless Instagram/Facebook media post (blank_root_allowed)", () => {
  beforeEach(() => setNetworksCatalog(networksCatalog()))
  afterEach(() => setNetworksCatalog(networksCatalog()))

  it.each([[IG], [FB], [X]])("%s takes a photo with no caption", (account) => {
    const result = validate({ ids: [account.id] })
    expect(result.publishTargetErrors[account.id]).toBeUndefined()
    expect(result.contentValid).toBe(true)
    expect(result.issues).toEqual([])
  })

  it("Bluesky still needs words beside it, said for Bluesky alone", () => {
    const result = validate({ ids: [BS.id, IG.id] })
    expect(result.publishTargetErrors[IG.id]).toBeUndefined()
    expect(result.publishTargetErrors[BS.id]).toBe("Part 1 needs text")
    expect(result.issues).toEqual([expect.stringMatching(/^Bluesky .*: Part 1 needs text$/)])
  })

  it("Bluesky alone is unchanged", () => {
    const result = validate({ ids: [BS.id] })
    expect(result.publishTargetErrors[BS.id]).toBe("Part 1 needs text")
    expect(result.contentValid).toBe(false)
  })

  it("a text-only post, media still uploading, or an answer to a comment needs a caption", () => {
    expect(validate({ ids: [IG.id], media: [] }).publishTargetErrors[IG.id]).toBe("Part 1 needs text")
    expect(validate({ ids: [IG.id], media: [pending] }).publishTargetErrors[IG.id]).toBe("Part 1 needs text")
    const answer = validate({ ids: [FB.id], initialPost: { replyTo: { id: "1_2", url: "" } } })
    expect(answer.publishTargetErrors[FB.id]).toBe("Part 1 needs text")
    expect(answer.contentValid).toBe(false)
  })

  it("only part 1: a later part (a comment) still needs words", () => {
    const thread = [{ content: "", mediaIds: ["photo"] }, { content: "", mediaIds: [] }]
    const result = validate({ ids: [FB.id], thread })
    expect(result.publishTargetErrors[FB.id]).toBe("Part 2 needs text")
    expect(result.contentValid).toBe(false)
  })

  // R2F-003: every account has its own caption, so the shared one goes nowhere
  // and its empty part 1 holds nothing back (a destination on it still needs it).
  it("an unused shared caption may stay empty when every account has its own", () => {
    const own = {
      [IG.id]: [{ content: "IG words", mediaIds: ["photo"] }],
      [FB.id]: [{ content: "FB words", mediaIds: ["photo"] }],
    }
    const result = validate({ ids: [IG.id, FB.id], own })
    expect(result.blankRootCopies.has("shared")).toBe(true)
    expect(result.contentValid).toBe(true)
    expect(result.issues).toEqual([])
  })

  it("the shared caption is still needed while one account inherits it", () => {
    const result = validate({ ids: [BS.id, IG.id], own: { [IG.id]: [{ content: "IG words", mediaIds: ["photo"] }] } })
    expect(result.blankRootCopies.has("shared")).toBe(false)
    expect(result.contentValid).toBe(false)
    expect(result.issues).toContain("All channels: Part 1 needs text")
  })

  it("an unused shared thread still needs words in its later parts", () => {
    const thread = [{ content: "", mediaIds: ["photo"] }, { content: "", mediaIds: [] }]
    const own = { [X.id]: [{ content: "Hook", mediaIds: [] }] }
    const result = validate({ ids: [X.id], thread, own })
    expect(result.contentValid).toBe(false)
    expect(result.issues).toEqual(["All channels: Part 2 needs text"])
  })

  it("an account's own captionless version, beside an X thread with words", () => {
    const thread = [{ content: "Hook", mediaIds: [] }, { content: "More", mediaIds: [] }]
    const result = validate({ ids: [X.id, IG.id], thread, own: { [IG.id]: [{ content: "", mediaIds: ["photo"] }] } })
    expect(result.publishTargetErrors[IG.id]).toBeUndefined()
    expect(result.publishTargetErrors[X.id]).toBeUndefined()
    expect(result.contentValid).toBe(true)
  })
})
