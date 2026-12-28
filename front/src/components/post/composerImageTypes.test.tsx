import { renderHook } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it } from "vitest"
import { setNetworksCatalog } from "@/lib/networkLimits"
import { networksCatalog } from "@/test/factories/networks"
import { makePostMedia } from "@/test/factories/posts"
import { IntlWrapper } from "@/test/render/providers"
import type { PartInput, PostMedia } from "@/types/post"
import type { ConnectorResponse } from "@/types/connector"
import type { ComposerAssistantScopeStage } from "@/components/post/composerContext"
import { DEFAULT_PLATFORM_SETTINGS } from "@/components/post/useComposerPlatformSettings"
import { useComposerValidation } from "./useComposerValidation"

/** A network's image types are checked on the parts it
 *  sends, as the send's preflight does — never on another part's GIF. */
const X = { id: "x-1", platform: "x" } as ConnectorResponse
const IG = { id: "ig-1", platform: "instagram" } as ConnectorResponse
const jpeg = makePostMedia({ id: "jpeg", mimeType: "image/jpeg" })
const gif = makePostMedia({ id: "gif", mimeType: "image/gif" })

function validate(thread: PartInput[], own: Record<string, PartInput[]> = {}, media: PostMedia[] = [jpeg, gif],
  instagram = IG, scheduleMode = "auto", extra: Partial<ComposerAssistantScopeStage> = {}) {
  const ctx = {
    connectors: [X, instagram], newPostConnectionId: X.id, isThread: true, threadMedia: media,
    selectedPublishAccounts: new Set([X.id, IG.id]), selectedScheduleAccounts: new Set([IG.id]),
    contentOverrides: {}, partsOverrides: own, activeCopyTarget: "shared",
    settingsForConnection: () => DEFAULT_PLATFORM_SETTINGS, lastPending: () => false, schedules: {}, existingRows: {},
    scheduleModeForAccount: () => scheduleMode, newPostMedia: [], newPostUploads: [],
    postConnectionIds: new Set([X.id, IG.id]), variantConnectionIds: new Set([X.id, IG.id]), canonicalParts: () => thread,
    effectivePartsFor: (id: string) => own[id] ?? thread, firstComment: "", commentOverrides: {}, ensurePublishPrefs: () => {}, ...extra,
  } as unknown as ComposerAssistantScopeStage
  return renderHook(() => useComposerValidation(ctx), { wrapper: IntlWrapper }).result.current
}

describe("image types per destination's parts", () => {
  beforeEach(() => setNetworksCatalog(networksCatalog()))
  afterEach(() => setNetworksCatalog(networksCatalog()))

  const thread = [{ content: "Hook", mediaIds: ["jpeg"] }, { content: "More", mediaIds: ["gif"] }]

  it("an X thread's GIF in part 2 never blocks Instagram's own one-part version", () => {
    const result = validate(thread, { [IG.id]: [{ content: "For Instagram", mediaIds: ["jpeg"] }] })
    expect(result.publishTargetErrors[IG.id]).toBeUndefined()
    expect(result.publishTargetErrors[X.id]).toBeUndefined()
  })

  it("checks multipart permission for the account's own version and automatic sends", () => {
    const instagram = { ...IG, capability_states: { thread: "needs_reconnect" as const } }
    const multipart = [{ content: "Hook", mediaIds: ["jpeg"] }, { content: "More", mediaIds: [] }]
    const result = validate(multipart, {}, [jpeg], instagram)
    expect(result.publishTargetErrors[IG.id]).toMatch(/reconnect this Instagram account/i)
    expect(result.scheduleTargetErrors[IG.id]).toBe(result.publishTargetErrors[IG.id])
    expect(validate(multipart, {}, [jpeg], instagram, "reminder").scheduleTargetErrors[IG.id]).toBeUndefined()
    expect(validate(multipart, { [IG.id]: [multipart[0]] }, [jpeg], instagram).scheduleTargetErrors[IG.id]).toBeUndefined()
  })

  it("checks a single post's effective first comment for publish and automatic scheduling", () => {
    const instagram = { ...IG, capability_states: { first_comment: "needs_reconnect" as const } }
    const parts = [thread[0]]
    const extra = { firstComment: "Source" }
    const blocked = validate(parts, {}, [jpeg], instagram, "auto", extra)
    expect(blocked.publishTargetErrors[IG.id]).toMatch(/reconnect this Instagram account/i)
    expect(blocked.scheduleTargetErrors[IG.id]).toBe(blocked.publishTargetErrors[IG.id])
    expect(validate(parts, {}, [jpeg], instagram, "reminder", extra).scheduleTargetErrors[IG.id]).toBeUndefined()
    expect(validate(parts, {}, [jpeg], instagram, "auto", {
      ...extra, commentOverrides: { [IG.id]: "" },
    }).publishTargetErrors[IG.id]).toBeUndefined()
  })

  it("the post's first comment never blocks a network that takes none: it goes out without it", () => {
    const video = makePostMedia({ id: "clip", mediaType: "video", mimeType: "video/mp4" })
    const parts = [{ content: "Watch", mediaIds: ["clip"] }]
    for (const platform of ["tiktok", "youtube"]) {
      const check = (extra: Partial<ComposerAssistantScopeStage>) =>
        validate(parts, {}, [video], { ...IG, platform }, "auto", extra).scheduleTargetErrors[IG.id]
      expect(check({ firstComment: "Source" })).toBe(check({}))
      expect(check({ firstComment: "Source" }) ?? "").not.toMatch(/comments/)
    }
  })

  it("checks the finisher grant only when the saved preference sends a finisher", () => {
    const account = { ...IG, platform: "threads", capability_states: { finisher: "needs_reconnect" as const } }
    const pref = { connection_id: IG.id, supported: true, finisher_text: "Fin", finisher_enabled: true,
      finisher_min_parts: 1, finisher_delay_seconds: null }
    const check = (min: number) => validate([thread[0]], {}, [jpeg], account, "auto", {
      publishPrefs: { [IG.id]: { ...pref, finisher_min_parts: min } },
    }).publishTargetErrors[IG.id]
    expect(check(1)).toMatch(/reconnect this Threads account/i)
    expect(check(2)).toBeUndefined()
  })

  it("checks a Mastodon server's own attachment allowance on the part and its post type", () => {
    const pics = Array.from({ length: 5 }, (_, i) => makePostMedia({ id: String(i), mimeType: "image/jpeg" }))
    const parts = [{ content: "Hello", mediaIds: pics.map((pic) => pic.id) }]
    const check = (max: number) => validate(parts, {}, pics, { ...IG, platform: "mastodon", media_item_limit: max })
    expect(check(6).publishTargetErrors[IG.id]).toBeUndefined()
    expect(check(2).scheduleTargetErrors[IG.id]).toMatch(/at most 2 images/)
  })

  it("still refuses a GIF Instagram would send", () => {
    const result = validate(thread, { [IG.id]: [{ content: "For Instagram", mediaIds: ["gif"] }] })
    expect(result.publishTargetErrors[IG.id]).toBe("Instagram accepts JPEG, PNG and WebP images only")
  })
})
