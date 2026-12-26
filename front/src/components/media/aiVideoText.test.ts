/** Why a voice's sample is left out of a clip, and what a stored model id means — read from the catalogue. */
import { createIntl } from "react-intl"
import { describe, expect, it } from "vitest"

import enMessages from "@/locales/en.json"
import type { AiVideoLeftOut, AiVideoModel, AiVideoModels } from "@/services/aiVideos"

import {
  aiVideoFailureText, currentVideoModel, isVideoChange, isVideoUpscale, peopleVideoModel, videoLeftOutLines, videoMakerOf,
  videoModelLabel, videoToolLabel,
} from "./aiVideoText"

const intl = createIntl({ locale: "en", messages: enMessages as Record<string, string> })

const model = (id: string, label: string, family: string, over: Partial<AiVideoModel> = {}) => ({
  id, label, family, maker: family === "Seedance" ? "bytedance" : "x-ai", takes_reference_photos: false, takes_reference_video: false,
  takes_reference_audio: false, max_reference_photos: 0, max_reference_videos: 0, max_reference_audios: 0,
  max_reference_audio_seconds: 0, ...over,
}) as AiVideoModel
const catalogue = {
  models: [
    model("m/main", "Main Two", "Seedance", { takes_reference_audio: true, max_reference_audios: 3, max_reference_audio_seconds: 15 }),
    model("m/flash", "Main Flash", "Seedance", { takes_reference_audio: true, max_reference_audios: 3, max_reference_audio_seconds: 15 }),
    model("m/people", "People Lite", "Grok Imagine"),
  ],
  default_model: "m/flash",
  people_model: "m/people",
  upscalers: [{ id: "u/one", key: "one", label: "Upscaler One", maker: "black-forest-labs" }],
  changers: [{ id: "c/one", key: "words", label: "Changer One", maker: "kling" }],
  retired: {
    "old/model": { label: "Old Model", replacement: "m/people" },
    "old/upscaler": { label: "Old Upscaler", replacement: "u/one" },
    old_key: { label: "Old Upscaler", replacement: "one" },
  },
} as unknown as AiVideoModels

const voice = (reason: AiVideoLeftOut["reason"]): AiVideoLeftOut => ({ slug: "maya-voice", name: "Maya voice", kind: "audio", count: 1, reason })
const lines = (reason: AiVideoLeftOut["reason"], modelId: string, side: "start" | "end" = "start") =>
  videoLeftOutLines([voice(reason)], { modelId, side, catalogue, intl })

describe("videoLeftOutLines, a voice's sample", () => {
  it("says each reason as the server does, the takers by their family", () => {
    expect(lines("frame", "m/flash", "end")).toEqual([
      "It ends on a photo, so @maya-voice's voice is left out: a video that starts or ends on a photo follows no audio.",
    ])
    expect(lines("model", "m/people")).toEqual(["People Lite doesn't take @maya-voice's voice — Seedance does."])
    expect(lines("limit", "m/flash")).toEqual([
      "Main Flash follows at most 3 audio files, 15 s together, so @maya-voice's voice is left out.",
    ])
    expect(lines("unread", "m/flash")).toEqual([
      "@maya-voice's voice sample is still being read, so it is left out — try again in a minute.",
    ])
  })

  it("keeps the photo and video lines beside it, and never reads a sample as a photo", () => {
    const out = videoLeftOutLines(
      [{ slug: "cafe", name: "Cafe", kind: "photo", count: 1, reason: "model" }, voice("model")],
      { modelId: "m/people", side: "start", catalogue, intl },
    )
    expect(out).toHaveLength(2)
    expect(out[0]).toMatch(/^People Lite doesn't take @cafe's photos/)
    expect(out[1]).toBe("People Lite doesn't take @maya-voice's voice — Seedance does.")
  })
})

describe("peopleVideoModel, after a refused real person", () => {
  const avatar = model("m/avatar", "Avatar", "HappyWan", {
    people_ok: true, takes_reference_photos: true, takes_reference_video: true, takes_reference_audio: true,
  })
  const people = { ...catalogue, models: [...catalogue.models.map((m) => (m.id === "m/people" ? { ...m, people_ok: true } : m)), avatar] }

  it("is the people model, or the one that also takes the photos and the voice the clip carries", () => {
    expect(peopleVideoModel(people)?.id).toBe("m/people")
    expect(peopleVideoModel(people, { photos: 2, audios: 1 })?.id).toBe("m/avatar")
    expect(peopleVideoModel(catalogue, { photos: 1 })).toBeNull()
  })
})

describe("a stored model id, by the catalogue", () => {
  it("names a model, a tool and a retired one by its own old name", () => {
    expect(videoModelLabel("m/flash", catalogue)).toBe("Main Flash")
    expect(videoModelLabel("u/one", catalogue)).toBe("Upscaler One")
    expect(videoModelLabel("old/model", catalogue)).toBe("Old Model")
    expect(videoModelLabel("old/upscaler", catalogue)).toBe("Old Upscaler")
    expect(videoModelLabel("never/heard", catalogue)).toBeNull()
  })

  it("knows an upscale or a change by the catalogue's tools, a retired upscaler's rows too", () => {
    expect(isVideoUpscale("u/one", catalogue)).toBe(true)
    expect(isVideoUpscale("old/upscaler", catalogue)).toBe(true)
    expect(isVideoUpscale("m/flash", catalogue)).toBe(false)
    expect(isVideoChange("c/one", catalogue)).toBe(true)
    expect(isVideoChange("u/one", catalogue)).toBe(false)
    expect(videoToolLabel("old/upscaler", catalogue)).toBe("Old Upscaler")
    expect(videoToolLabel("m/flash", catalogue)).toBeNull()
  })

  it("gives each its maker, a retired one none", () => {
    expect(videoMakerOf("m/flash", catalogue)).toBe("bytedance")
    expect(videoMakerOf("u/one", catalogue)).toBe("black-forest-labs")
    expect(videoMakerOf("c/one", catalogue)).toBe("kling")
    expect(videoMakerOf("old/model", catalogue)).toBeNull()
  })

  it("moves a retired model to its replacement, said; a listed one stays; the people model by the catalogue", () => {
    expect(currentVideoModel("m/main", catalogue)).toEqual({ model: catalogue.models[0], retiredFrom: null })
    expect(currentVideoModel("old/model", catalogue)).toEqual({ model: catalogue.models[2], retiredFrom: "Old Model" })
    expect(currentVideoModel("never/heard", catalogue)).toBeNull()
    expect(peopleVideoModel(catalogue)?.id).toBe("m/people")
  })


})
