import { createIntl } from "react-intl"
import { describe, expect, it } from "vitest"

import en from "@/locales/en.json"
import type { AiVideoModels } from "@/services/aiVideos"
import type { ChatVideoCard } from "@/types/session"

import { EMPTY_VIDEO } from "./videoCardParts"
import { photoVideoFill, sceneModel, videoChoiceFill, videoWritePostFill } from "./videoCardFills"

const intl = createIntl({ locale: "en", messages: en as Record<string, string> })
const model = (id: string, over: object = {}) => ({
  id, label: id, aspects: ["9:16", "16:9"], durations: [4, 8], ui_durations: [4, 8], resolutions: ["480p", "720p"],
  sound: "optional", frames: ["first_frame"], takes_reference_photos: false,
  defaults: { aspect: "9:16", duration: 4, resolution: "720p", sound: true }, ...over,
})
const catalogue = {
  default_model: "grok",
  models: [model("grok"), model("Seedance 2.0 Fast", { takes_reference_photos: true, aspects: ["9:16", "1:1", "16:9"] })],
} as unknown as AiVideoModels

const refused = (over: Partial<ChatVideoCard> = {}): ChatVideoCard => ({
  ...EMPTY_VIDEO, prompt: "Saint Nicholas puts the gift on the table", model: "grok", aspect: "16:9", durationS: 8, resolution: "720p", sound: true,
  startFrame: { kind: "chat_photo", id: "p2", n: 2, url: "https://x/p2.jpg" },
  referencePhotos: [{ kind: "chat_photo", id: "p3", n: 3, url: "https://x/p3.jpg" }],
  ...over,
})

describe("videoChoiceFill (a refused photo for the scene, its two ways as buttons)", () => {
  it("draw: the start frame drawn first with the scene's photos, on the same model (the pill untouched)", () => {
    const fill = videoChoiceFill(refused(), "draw", catalogue, intl)
    expect(fill?.text).toBe("First draw Photo 2 with Photo 3 in it, then bring that picture to life: Saint Nicholas puts the gift on the table")
    expect(fill?.photos?.map((p) => p.kind === "chat_photo" && p.photo.id)).toEqual(["p2", "p3"])
    expect(fill?.video).toBeUndefined()
  })

  it("scene: every photo into the scene on the model that takes them, the pill moved to it", () => {
    const fill = videoChoiceFill(refused(), "scene", catalogue, intl)
    expect(fill?.text).toBe("Put Photo 2 and Photo 3 into the scene: Saint Nicholas puts the gift on the table")
    expect(fill?.video).toEqual({ model: "Seedance 2.0 Fast", choice: { aspect: "16:9", duration: 8, resolution: "720p", sound: true } })
  })

  it("with no frame, the draw names only the scene; with no scene photo there is no choice", () => {
    expect(videoChoiceFill(refused({ startFrame: null }), "draw", catalogue, intl)?.text)
      .toBe("First draw a picture with Photo 3 in it, then bring it to life: Saint Nicholas puts the gift on the table")
    expect(videoChoiceFill(refused({ referencePhotos: [] }), "draw", catalogue, intl)).toBeNull()
  })

  it("a Seedance card keeps its own model for the scene", () => {
    expect(sceneModel(refused({ model: "Seedance 2.0 Fast" }), catalogue)?.id).toBe("Seedance 2.0 Fast")
    expect(sceneModel(refused(), { ...catalogue, models: [model("grok")] } as unknown as AiVideoModels)).toBeNull()
  })
})

describe("the cards' composer fills", () => {
  it("a video's Write a post names Video N, or carries the clip", () => {
    const file = { id: "v4", url: "https://x/v.mp4", video: true }
    expect(videoWritePostFill(refused({ videoN: 4 }), file, intl)).toEqual({ text: "Write a post for Video 4" })
    expect(videoWritePostFill(refused({ videoN: null }), file, intl)).toEqual({ photos: [{ kind: "chat_photo", photo: file }], text: "Write a post for this video" })
  })

  it("an image's Make a video: the photo as the start, the pill on, the words begun", () => {
    expect(photoVideoFill({ id: "p2", n: 2, url: "u" }, intl)).toEqual({
      photos: [{ kind: "chat_photo", photo: { id: "p2", n: 2, url: "u" } }], text: "Create a video: ", videoOn: true,
    })
  })
})
