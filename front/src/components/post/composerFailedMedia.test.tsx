import { renderHook } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it } from "vitest"
import { setNetworksCatalog } from "@/lib/networkLimits"
import { networksCatalog } from "@/test/factories/networks"
import { makePostMedia } from "@/test/factories/posts"
import { IntlWrapper } from "@/test/render/providers"
import type { UploadItem } from "@/hooks/media/mediaUploadItems"
import type { PartInput, PostMedia } from "@/types/post"
import type { ConnectorResponse } from "@/types/connector"
import type { ComposerAssistantScopeStage } from "@/components/post/composerContext"
import { DEFAULT_PLATFORM_SETTINGS } from "@/components/post/useComposerPlatformSettings"
import { useComposerValidation } from "./useComposerValidation"

/** A failed upload tile and an expired ("removed") attachment
 *  send nothing, so no media count or image type issue counts them. */
const X = { id: "x-1", platform: "x" } as ConnectorResponse
const IG = { id: "ig-1", platform: "instagram" } as ConnectorResponse
const pics = Array.from({ length: 20 }, (_, i) => makePostMedia({ id: `p${i}`, mimeType: "image/jpeg" }))
const upload = (type: string, status: UploadItem["status"]): UploadItem =>
  ({ id: `u-${type}-${status}`, file: new File(["x"], "f", { type }), progress: 0, status })

function validate(account: ConnectorResponse, { media = [], uploads = [], thread }: {
  media?: PostMedia[], uploads?: UploadItem[], thread?: PartInput[]
}) {
  const parts = thread ?? [{ content: "Hello", mediaIds: media.map((m) => m.id) }]
  const ctx = {
    connectors: [account], newPostConnectionId: account.id, isThread: !!thread,
    threadMedia: thread ? media : [], newPostMedia: thread ? [] : media, newPostUploads: uploads,
    selectedPublishAccounts: new Set([account.id]), selectedScheduleAccounts: new Set<string>(),
    contentOverrides: {}, partsOverrides: {}, activeCopyTarget: "shared",
    settingsForConnection: () => DEFAULT_PLATFORM_SETTINGS, lastPending: () => false, schedules: {}, existingRows: {},
    scheduleModeForAccount: () => "auto", postConnectionIds: new Set([account.id]), variantConnectionIds: new Set([account.id]),
    canonicalParts: () => parts, effectivePartsFor: () => parts, firstComment: "",
    commentOverrides: {}, ensurePublishPrefs: () => {},
  } as unknown as ComposerAssistantScopeStage
  const result = renderHook(() => useComposerValidation(ctx), { wrapper: IntlWrapper }).result.current
  return result.publishTargetErrors[account.id]
}

describe("failed and expired media send nothing", () => {
  beforeEach(() => setNetworksCatalog(networksCatalog()))
  afterEach(() => setNetworksCatalog(networksCatalog()))

  it("20 images and a failed image tile name no over-cap issue on X", () => {
    expect(validate(X, { media: pics, uploads: [upload("image/jpeg", "uploading")] })).toMatch(/20 images/)
    expect(validate(X, { media: pics, uploads: [upload("image/jpeg", "error")] })).toBeUndefined()
  })

  it("a failed GIF tile names no Instagram GIF issue", () => {
    expect(validate(IG, { media: [pics[0]], uploads: [upload("image/gif", "uploading")] })).toMatch(/JPEG, PNG and WebP/)
    expect(validate(IG, { media: [pics[0]], uploads: [upload("image/gif", "error")] })).toBeUndefined()
  })

  it("an expired GIF names no Instagram GIF issue, in a post or a thread part", () => {
    const gif = makePostMedia({ id: "gif", mimeType: "image/gif" })
    const expired = { ...gif, status: "removed" as const }
    expect(validate(IG, { media: [pics[0], gif] })).toMatch(/JPEG, PNG and WebP/)
    expect(validate(IG, { media: [pics[0], expired] })).toBeUndefined()
    const thread = [{ content: "Hook", mediaIds: ["p0", "gif"] }, { content: "More", mediaIds: [] }]
    expect(validate(IG, { media: [pics[0], gif], thread })).toMatch(/JPEG, PNG and WebP/)
    expect(validate(IG, { media: [pics[0], expired], thread })).toBeUndefined()
  })

  it("an expired 21st image names no over-cap issue on an X thread part", () => {
    const extra = makePostMedia({ id: "p20", mimeType: "image/jpeg" })
    const thread = [{ content: "Hook", mediaIds: [...pics, extra].map((m) => m.id) }, { content: "More", mediaIds: [] }]
    expect(validate(X, { media: [...pics, extra], thread })).toMatch(/20 images/)
    expect(validate(X, { media: [...pics, { ...extra, status: "removed" }], thread })).toBeUndefined()
  })
})
