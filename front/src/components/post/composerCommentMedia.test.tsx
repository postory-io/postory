import { renderHook } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it } from "vitest"
import { setNetworksCatalog } from "@/lib/networkLimits"
import { networksCatalog } from "@/test/factories/networks"
import { makePostMedia } from "@/test/factories/posts"
import { IntlWrapper } from "@/test/render/providers"
import type { PartInput, Post, PostMedia } from "@/types/post"
import type { ConnectorResponse } from "@/types/connector"
import type { ComposerAssistantScopeStage } from "@/components/post/composerContext"
import { DEFAULT_PLATFORM_SETTINGS } from "@/components/post/useComposerPlatformSettings"
import { useComposerValidation } from "./useComposerValidation"

/** A part that goes out as a comment is held to its network's
 *  catalog `comment_media` (Facebook's one photo, no video), as the server's
 *  preflight refuses it — on that target and that part alone. */
const X = { id: "x-1", platform: "x", platform_username: "ann" } as ConnectorResponse
const FB = { id: "fb-1", platform: "facebook" } as ConnectorResponse
const THREADS = { id: "th-1", platform: "threads", reply_permission: true } as ConnectorResponse
const photo = (id: string) => makePostMedia({ id, mimeType: "image/jpeg" })
const video = makePostMedia({ id: "v", mediaType: "video", mimeType: "video/mp4", fileSize: 1024 })
const MESSAGE = "A Facebook comment takes one photo at most, and no video"

function validate(opts: { ids: string[]; parts: PartInput[]; media: PostMedia[]; initialPost?: Partial<Post> }) {
  const isThread = opts.parts.length > 1
  const ctx = {
    connectors: [X, FB, THREADS], newPostConnectionId: opts.ids[0], isThread,
    threadMedia: isThread ? opts.media : [], newPostMedia: isThread ? [] : opts.media, newPostUploads: [],
    selectedPublishAccounts: new Set(opts.ids), selectedScheduleAccounts: new Set(opts.ids),
    contentOverrides: {}, partsOverrides: {}, activeCopyTarget: "shared",
    settingsForConnection: () => DEFAULT_PLATFORM_SETTINGS, lastPending: () => false,
    schedules: Object.fromEntries(opts.ids.map((id) => [id, { date: "2099-01-01", time: "10:00" }])),
    existingRows: {}, scheduleModeForAccount: () => "auto", postConnectionIds: new Set(opts.ids), variantConnectionIds: new Set(opts.ids),
    canonicalParts: () => opts.parts, effectivePartsFor: () => opts.parts,
    firstComment: "", commentOverrides: {}, initialPost: opts.initialPost,
  } as unknown as ComposerAssistantScopeStage
  return renderHook(() => useComposerValidation(ctx), { wrapper: IntlWrapper }).result.current
}

const thread = (...mediaIds: string[][]): PartInput[] => mediaIds.map((ids, index) => ({ content: `part ${index + 1}`, mediaIds: ids }))

describe("a Facebook comment part's media (comment_media)", () => {
  beforeEach(() => setNetworksCatalog(networksCatalog()))
  afterEach(() => setNetworksCatalog(networksCatalog()))

  it("two photos in part 2 block Facebook alone, on part 2", () => {
    const result = validate({ ids: [FB.id, X.id], parts: thread(["a"], ["b", "c"]), media: [photo("a"), photo("b"), photo("c")] })
    expect(result.publishTargetErrors[FB.id]).toBe(`${MESSAGE} in thread part 2`)
    expect(result.publishTargetParts[FB.id]).toBe(2)
    expect(result.scheduleTargetErrors[FB.id]).toBe(`${MESSAGE} in thread part 2`)
    expect(result.scheduleTargetParts[FB.id]).toBe(2)
    expect(result.publishTargetErrors[X.id]).toBeUndefined()
    expect(result.scheduleTargetErrors[X.id]).toBeUndefined()
    // A plain draft save is not judged by a destination's media.
    expect(result.contentValid).toBe(true)
  })

  it("a video in part 2 blocks Facebook", () => {
    const result = validate({ ids: [FB.id], parts: thread([], ["v"]), media: [video] })
    expect(result.publishTargetErrors[FB.id]).toBe(`${MESSAGE} in thread part 2`)
    expect(result.publishTargetParts[FB.id]).toBe(2)
  })

  it("one photo in part 2, and several photos in part 1, are fine", () => {
    const result = validate({ ids: [FB.id], parts: thread(["a", "b"], ["c"]), media: [photo("a"), photo("b"), photo("c")] })
    expect(result.publishTargetErrors[FB.id]).toBeUndefined()
    expect(result.scheduleTargetErrors[FB.id]).toBeUndefined()
  })

  it("a network with no comment_media is not held to it", () => {
    const result = validate({ ids: [THREADS.id], parts: thread(["a"], ["b", "c"]), media: [photo("a"), photo("b"), photo("c")] })
    expect(result.publishTargetErrors[THREADS.id]).toBeUndefined()
  })

  it("an answer to a received Facebook comment applies it from part 1", () => {
    const media = [photo("a"), photo("b")]
    const parts = [{ content: "thanks", mediaIds: ["a", "b"] }]
    const answer = validate({ ids: [FB.id], parts, media, initialPost: { replyTo: { platformPostId: "901_1" } } as unknown as Partial<Post> })
    expect(answer.publishTargetErrors[FB.id]).toBe(MESSAGE)
    expect(validate({ ids: [FB.id], parts, media }).publishTargetErrors[FB.id]).toBeUndefined()
  })
})
