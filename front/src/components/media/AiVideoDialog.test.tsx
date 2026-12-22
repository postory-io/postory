import { describe, expect, it } from "vitest"

import type { AiVideoModel, AiVideoModels } from "@/services/aiVideos"

import { generateState, peopleFallback } from "./AiVideoDialog"
import { videoFramePixels } from "./VideoChips"
import { aiVideoFromPrice, aiVideoPrice, choiceFor } from "./useAiVideoForm"

/** Two models shaped as `GET /api/videos/models` answers (prices trimmed to what the cases read). */
const grok: AiVideoModel = {
  id: "x-ai/grok-imagine-video-1.5-lite", label: "Grok Imagine Lite", short_label: "Grok Lite", chat_key: "grok_lite", maker: "x-ai", family: "Grok Imagine", roles: ["cheap"], continues_by: "frame", summary: "Fastest and cheapest", badges: ["people", "sound"],
  people_ok: true, confirm_first: false, prompt_max: 2000, takes_reference_video: false, max_reference_videos: 0, max_reference_seconds: 0, takes_reference_photos: false, max_reference_photos: 0, takes_reference_audio: false, max_reference_audios: 0, max_reference_audio_seconds: 0, frames: ["first_frame"], aspects: ["9:16", "1:1", "16:9"], durations: [3, 4, 5], ui_durations: [3, 4, 5],
  resolutions: ["480p", "720p"], sizes: { "480p": { "9:16": [480, 848] } }, sound: "always", defaults: { aspect: "9:16", duration: 5, resolution: "480p", sound: true },
  prices: {
    "480p": { "9:16": { "3": { on: 10 }, "4": { on: 13 }, "5": { on: 17 } }, "1:1": { "3": { on: 10 } }, "16:9": { "3": { on: 10 } } },
    "720p": { "9:16": { "3": { on: 15 } } },
  },
  photo_extra: { "480p": { "9:16": { "3": { on: 2 } } } },
}

const people: AiVideoModel = {
  id: "m/people", label: "People Model", short_label: "People", chat_key: "people", maker: "m", family: "People", roles: ["people"], continues_by: "frame", summary: "People on a budget", badges: ["people", "end_frame", "sound"],
  people_ok: true, confirm_first: false, prompt_max: 2000, takes_reference_video: false, max_reference_videos: 0, max_reference_seconds: 0, takes_reference_photos: false, max_reference_photos: 0, takes_reference_audio: false, max_reference_audios: 0, max_reference_audio_seconds: 0, frames: ["first_frame", "last_frame"], aspects: ["9:16", "16:9"], durations: [4, 6, 8], ui_durations: [4, 6, 8],
  resolutions: ["720p", "1080p"], sizes: {}, sound: "optional", defaults: { aspect: "9:16", duration: 6, resolution: "720p", sound: true },
  prices: {
    "720p": { "9:16": { "4": { on: 33, off: 20 }, "6": { on: 50, off: 30 }, "8": { on: 66, off: 40 } } },
    "1080p": { "9:16": { "4": { on: 53, off: 33 } } },
  },
  photo_extra: null,
}

const catalogue = { models: [grok, people], default_model: grok.id, people_model: people.id, default_aspect: "9:16", ui_durations: [3, 4, 5, 6, 8], prompt_max: 2000 } as AiVideoModels

describe("the dialog's price", () => {
  it("reads the matrix for the choice and adds a start photo's extra", () => {
    const choice = { aspect: "9:16", duration: 3, resolution: "480p", sound: true }
    expect(aiVideoPrice(grok, choice, false)).toBe(10)
    expect(aiVideoPrice(grok, choice, true)).toBe(12)
  })

  it("prices sound off only where the model lets the user turn it off", () => {
    expect(aiVideoPrice(people, { aspect: "9:16", duration: 4, resolution: "720p", sound: false }, false)).toBe(20)
    // An `always` model has no off price: its sound is on whatever the choice says.
    expect(aiVideoPrice(grok, { aspect: "9:16", duration: 3, resolution: "480p", sound: false }, false)).toBe(10)
  })

  it("is null for a choice the matrix lacks (no Generate price)", () => {
    expect(aiVideoPrice(grok, { aspect: "1:1", duration: 5, resolution: "720p", sound: true }, false)).toBeNull()
  })

  it("prices a reference video by the clip's and the reference's whole seconds together", () => {
    const flash = {
      ...grok, id: "bytedance/seedance-2.6", takes_reference_video: true, max_reference_videos: 3, max_reference_seconds: 15,
      reference_prices: { "480p": { "9:16": { "8": 30, "9": 34 } } },
    } as AiVideoModel
    const choice = { aspect: "9:16", duration: 4, resolution: "480p", sound: true }
    expect(aiVideoPrice(flash, choice, false, 4)).toBe(30)
    expect(aiVideoPrice(flash, choice, false, 4.2)).toBe(34)
    expect(aiVideoPrice(flash, choice, false, 20)).toBeNull()
    expect(aiVideoPrice(flash, { ...choice, duration: 3 }, false)).toBe(10)
  })

  it("shows the least a model costs as its 'from' price", () => {
    expect(aiVideoFromPrice(grok)).toBe(10)
    expect(aiVideoFromPrice(people)).toBe(20)
  })
})

describe("videoFramePixels", () => {
  it("shows the size the catalogue sends for the choice, and none it doesn't know (never a guess)", () => {
    expect(videoFramePixels(grok, "480p", "9:16")).toEqual([480, 848])
    expect(videoFramePixels(grok, "480p", "16:9")).toBeNull()
    expect(videoFramePixels(people, "720p", "9:16")).toBeNull()
  })
})

describe("choiceFor", () => {
  it("keeps what the model takes and moves the rest to its nearest or its default", () => {
    expect(choiceFor(people, { aspect: "1:1", duration: 5, resolution: "480p", sound: false }))
      .toEqual({ aspect: "9:16", duration: 6, resolution: "720p", sound: false })
    expect(choiceFor(grok, { aspect: "16:9", duration: 3, resolution: "720p", sound: false }))
      .toEqual({ aspect: "16:9", duration: 3, resolution: "720p", sound: true })
  })
})

describe("generateState", () => {
  it("offers Buy credits when the balance is short of the price", () => {
    expect(generateState({ price: 12, balance: 5, missing: null, busy: false })).toEqual({ kind: "buy", needed: 7 })
  })

  it("keeps Generate while working, and off until nothing is missing", () => {
    expect(generateState({ price: 12, balance: 5, missing: null, busy: true })).toEqual({ kind: "generate", disabled: true })
    expect(generateState({ price: 12, balance: 100, missing: "photo", busy: false })).toEqual({ kind: "generate", disabled: true })
    expect(generateState({ price: 12, balance: 100, missing: null, busy: false })).toEqual({ kind: "generate", disabled: false })
    // An unknown balance never blocks: the server's credit_limit is the global dialog's.
    expect(generateState({ price: 12, balance: null, missing: null, busy: false })).toEqual({ kind: "generate", disabled: false })
  })
})

describe("peopleFallback", () => {
  it("makes the same request on People Model at its nearest shape and length, with its price", () => {
    const request = {
      model: "bytedance/seedance-2.6", prompt: "",
      choice: { aspect: "1:1", duration: 5, resolution: "480p", sound: true },
      startFrame: { kind: "library" as const, id: "a" }, endFrame: null, startPhoto: null, endPhoto: null, references: [], referencePhotos: [], replaceMediaId: null,
    }
    const offer = peopleFallback(catalogue, request)
    expect(offer?.request.model).toBe(people.id)
    expect(offer?.request.choice).toEqual({ aspect: "9:16", duration: 6, resolution: "720p", sound: true })
    expect(offer?.request.startFrame).toEqual({ kind: "library", id: "a" })
    expect(offer?.price).toBe(50)
    expect(offer?.label).toBe("People Model")
  })

  it("offers no people clip for a video with reference photos the people model can't put in", () => {
    const logo = { ref: { kind: "library" as const, id: "logo" }, url: null }
    const request = {
      model: "bytedance/seedance-2.6", prompt: "a cat surfs, the logo on the board",
      choice: { aspect: "9:16", duration: 4, resolution: "480p", sound: true },
      startFrame: null, endFrame: null, startPhoto: null, endPhoto: null, references: [], referencePhotos: [logo], replaceMediaId: null,
    }
    expect(peopleFallback(catalogue, request)).toBeNull()
  })
})
