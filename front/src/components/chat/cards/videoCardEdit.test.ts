import { createIntl } from "react-intl"
import { beforeEach, describe, expect, it, vi } from "vitest"

import type { AiVideoModels } from "@/services/aiVideos"
import { EMPTY_VIDEO } from "./videoCardParts"
import type { ChatVideoCard } from "@/types/session"

const getAiVideoGeneration = vi.fn()
const getLibraryAsset = vi.fn()
vi.mock("@/services/aiVideos", () => ({ getAiVideoGeneration: (id: string) => getAiVideoGeneration(id) }))
vi.mock("@/services/mediaLibrary", () => ({ getLibraryAsset: (id: string) => getLibraryAsset(id) }))

const { videoCardEdit } = await import("./videoCardEdit")
const { promptWithSkills } = await import("@/components/media/mediaAiEdit")

const intl = createIntl({ locale: "en", messages: {} })
const model = (id: string, over: object = {}) => ({
  id, label: id, aspects: ["9:16", "16:9"], durations: [4, 8], ui_durations: [4, 8], resolutions: ["480p", "720p"],
  sound: "optional", frames: ["first_frame"], takes_reference_video: false, max_reference_seconds: 0,
  defaults: { aspect: "9:16", duration: 4, resolution: "720p", sound: true }, ...over,
})
const catalogue = {
  default_model: "grok",
  models: [model("grok"), model("people", { frames: ["first_frame", "last_frame"] }), model("seedance", { takes_reference_video: true, max_reference_seconds: 15, takes_reference_photos: true, max_reference_photos: 9 })],
} as unknown as AiVideoModels

const card = (over: Partial<ChatVideoCard>): ChatVideoCard => ({
  ...EMPTY_VIDEO, prompt: "She waves", model: "people", aspect: "16:9", durationS: 8, resolution: "480p", sound: false,
  generation: { id: "g1", status: "succeeded", errorCode: null, priceCredits: 10, creditsCharged: 10 },
  url: "https://x/v.mp4", ...over,
})

beforeEach(() => {
  getAiVideoGeneration.mockReset()
  getLibraryAsset.mockReset()
})

describe("videoCardEdit", () => {
  it("puts back the words, the current model, settings and both frames in order", async () => {
    getAiVideoGeneration.mockResolvedValue({ prompt: "She waves", skills: [{ slug: "noir", auto: false }, { slug: "auto-pick", auto: true }], video: { asset_id: "a1", url: "u", duration_seconds: 8 } })
    getLibraryAsset.mockResolvedValue({ ai: { current_model_id: "people", inputs: [
      { role: "start", kind: "chat_photo", id: "p1", url: "https://x/p1.jpg", available: true },
      { role: "end", kind: "library", id: "l2", url: "https://x/l2.jpg", available: true },
    ] } })
    const plan = await videoCardEdit(card({
      model: "old-retired",
      startFrame: { kind: "chat_photo", id: "p1", n: 2, url: "https://x/p1.jpg" },
      endFrame: { kind: "library", id: "l2", n: null, url: "https://x/l2.jpg" },
    }), catalogue, intl)
    expect(plan?.fill.text).toBe("Make a video that starts on Photo 2 and ends on the 2nd photo: /noir She waves")
    expect(plan?.fill.video).toEqual({ model: "people", choice: { aspect: "16:9", duration: 8, resolution: "480p", sound: false } })
    expect(plan?.fill.photos).toEqual([
      { kind: "chat_photo", photo: { id: "p1", url: "https://x/p1.jpg", n: 2 } },
      { kind: "library", assetId: "l2", url: "https://x/l2.jpg", name: "End photo" },
    ])
    expect(plan?.notes).toEqual([])
  })

  it("leaves a gone start out with its end, and says so", async () => {
    getAiVideoGeneration.mockResolvedValue({ prompt: "Hi", video: { asset_id: "a1", url: "u", duration_seconds: 8 } })
    getLibraryAsset.mockResolvedValue({ ai: { current_model_id: "people", inputs: [
      { role: "start", kind: "chat_photo", id: "p1", url: null, available: false },
      { role: "end", kind: "chat_photo", id: "p2", url: "https://x/p2.jpg", available: true },
    ] } })
    const plan = await videoCardEdit(card({
      startFrame: { kind: "chat_photo", id: "p1", n: 1, url: null },
      endFrame: { kind: "chat_photo", id: "p2", n: 2, url: "https://x/p2.jpg" },
    }), catalogue, intl)
    expect(plan?.fill.photos).toEqual([])
    expect(plan?.notes).toEqual(["1 file it was made from is gone and was left out."])
  })

  it("a made clip on a model that follows one: the clip itself in the strip and its words, its frames left", async () => {
    getAiVideoGeneration.mockResolvedValue({ prompt: "Hi", video: { asset_id: "a9", url: "https://x/a9.mp4", poster_url: null, duration_seconds: 5 } })
    getLibraryAsset.mockResolvedValue({ ai: { current_model_id: "seedance", inputs: [
      { role: "start", kind: "chat_photo", id: "p1", url: "https://x/p1.jpg", available: true },
    ] } })
    const plan = await videoCardEdit(card({
      model: "seedance", videoN: 6, chatAttachmentId: "v6", durationSeconds: 5,
      startFrame: { kind: "chat_photo", id: "p1", n: 1, url: "https://x/p1.jpg" },
    }), catalogue, intl)
    expect(plan?.fill.text).toBe("Make a video like Video 6: Hi")
    expect(plan?.fill.photos).toEqual([{ kind: "chat_photo", photo: { id: "v6", n: 6, url: "https://x/v.mp4", video: true, seconds: 5 } }])
    expect(plan?.fill.video.model).toBe("seedance")
  })

  it("a made clip on a model that follows none: its words and the photos it was made from, never \"Remake\"", async () => {
    getAiVideoGeneration.mockResolvedValue({ prompt: "Hi", video: { asset_id: "a9", url: "https://x/a9.mp4", poster_url: null, duration_seconds: 8 } })
    getLibraryAsset.mockResolvedValue({ ai: { current_model_id: "people", inputs: [
      { role: "start", kind: "chat_photo", id: "p1", url: "https://x/p1.jpg", available: true },
    ] } })
    const plan = await videoCardEdit(card({ videoN: 4, chatAttachmentId: "v4", startFrame: { kind: "chat_photo", id: "p1", n: 2, url: "https://x/p1.jpg" } }), catalogue, intl)
    expect(plan?.fill.text).toBe("Make a video: Hi")
    expect(plan?.fill.photos).toEqual([{ kind: "chat_photo", photo: { id: "p1", url: "https://x/p1.jpg", n: 2 } }])
  })

  it("puts a reference photo (the logo) back after the frames; a gone one is left out and said", async () => {
    getAiVideoGeneration.mockResolvedValue({ prompt: "A cat surfs, the logo on the board", skills: [], asset_id: "a1", video: null })
    getLibraryAsset.mockResolvedValue({ ai: { current_model_id: "seedance", inputs: [
      { role: "reference_photo", kind: "chat_photo", id: "logo", url: "https://x/logo.png", available: true },
      { role: "reference_photo", kind: "chat_photo", id: "old", url: null, available: false },
    ] } })
    const plan = await videoCardEdit(card({
      model: "seedance", referencePhotos: [
        { kind: "chat_photo", id: "logo", n: 1, url: "https://x/logo.png" },
        { kind: "chat_photo", id: "old", n: 2, url: "https://x/old.png" },
      ],
    }), catalogue, intl)
    expect(plan?.fill.photos).toEqual([{ kind: "chat_photo", photo: { id: "logo", url: "https://x/logo.png", n: 1 } }])
    expect(plan?.notes[0]).toContain("1 file it was made from is gone")
  })

  it("still puts back what the card holds when its generation can't be read", async () => {
    getAiVideoGeneration.mockRejectedValue(new Error("offline"))
    const plan = await videoCardEdit(card({ startFrame: { kind: "chat_photo", id: "p1", n: 1, url: "https://x/p1.jpg" } }), catalogue, intl)
    expect(plan?.fill.text).toBe("Make a video: She waves")
    expect(plan?.fill.video.model).toBe("people")
    expect(plan?.fill.photos).toHaveLength(1)
    expect(getLibraryAsset).not.toHaveBeenCalled()
  })

  it("a post's video: the new clip takes its place on that post; a chat video's has no place to take", async () => {
    getAiVideoGeneration.mockResolvedValue({ prompt: "She waves" })
    const onPost = await videoCardEdit(card({
      target: "post", sessionPostId: "sp2",
      placedOn: [{ sessionPostId: "sp1", number: 1, mediaId: "m1" }, { sessionPostId: "sp2", number: 2, mediaId: "m2" }],
    }), catalogue, intl)
    expect(onPost?.fill.videoReplace).toEqual({ sessionPostId: "sp2", mediaId: "m2" })
    const moved = await videoCardEdit(card({ target: "post", sessionPostId: "sp9", placedOn: [{ sessionPostId: "sp1", number: 1, mediaId: "m1" }] }), catalogue, intl)
    expect(moved?.fill.videoReplace).toEqual({ sessionPostId: "sp1", mediaId: "m1" })
    expect((await videoCardEdit(card({ target: "post", sessionPostId: "sp2", placedOn: [] }), catalogue, intl))?.fill.videoReplace).toBeUndefined()
    expect((await videoCardEdit(card({}), catalogue, intl))?.fill.videoReplace).toBeUndefined()
  })

  it("has nothing to put back before the models load", async () => {
    getAiVideoGeneration.mockResolvedValue({ prompt: "Hi" })
    expect(await videoCardEdit(card({}), null, intl)).toBeNull()
  })
})

describe("promptWithSkills", () => {
  it("adds the user's own skills not typed already, never the router's", () => {
    expect(promptWithSkills("/noir a cat", [{ slug: "noir" }, { slug: "slow", auto: false }, { slug: "x", auto: true }])).toBe("/slow /noir a cat")
    expect(promptWithSkills("a cat", null)).toBe("a cat")
  })
})
