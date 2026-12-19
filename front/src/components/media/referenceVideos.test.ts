import { describe, expect, it } from "vitest"

import { safeLocalStorage } from "@/lib/safeStorage"
import { readComposerVideo, rememberComposerVideo, videoDefaults } from "@/lib/aiVideoMemory"
import type { AiVideoModel } from "@/services/aiVideos"

import { referenceRefs, referenceRoom, referenceSeconds } from "./useAiVideoForm"

const KEY = "postory.ai_video.composer"
const seedance = { takes_reference_video: true, max_reference_videos: 3, max_reference_seconds: 15 } as AiVideoModel

describe("several reference videos (up to the model's most, its seconds together)", () => {
  it("has room while the count and the seconds together are under the model's", () => {
    const five = (id: string) => ({ id, url: null, seconds: 5 })
    expect(referenceRoom(seedance, [five("a"), five("b")])).toBe(true)
    expect(referenceRoom(seedance, [five("a"), five("b"), { id: "c", url: null, seconds: 2 }])).toBe(false)
    expect(referenceRoom(seedance, [{ seconds: 15 }])).toBe(false)
    expect(referenceRoom({ ...seedance, takes_reference_video: false } as AiVideoModel, [])).toBe(false)
    expect(referenceSeconds([five("a"), { seconds: 6.5 }])).toBe(11.5)
    expect(referenceRefs([five("a"), { id: "c2", url: null, seconds: 3, kind: "chat_video" }]))
      .toEqual([{ kind: "library", id: "a" }, { kind: "chat_video", id: "c2" }])
  })

  it("the Video pill remembers its settings only: a message's reference videos and audio are that message's", () => {
    const pick = { model: "seedance", aspect: "9:16", duration: 4, resolution: "480p", sound: true }
    rememberComposerVideo(pick)
    expect(readComposerVideo()).toMatchObject(pick)
    expect(videoDefaults()).toEqual({ model: "seedance", aspect: "9:16", durationS: 4, resolution: "480p", sound: true })
    expect(JSON.parse(safeLocalStorage.getItem(KEY) ?? "{}")).not.toHaveProperty("references")
    safeLocalStorage.removeItem(KEY)
  })

  it("reads a pill saved with references before: its settings, never the old references", () => {
    safeLocalStorage.setItem(KEY, JSON.stringify({ model: "seedance", reference: { id: "v1", url: "u1", seconds: 5 } }))
    expect(readComposerVideo().model).toBe("seedance")
    expect(videoDefaults()?.referenceVideos).toBeUndefined()
    safeLocalStorage.removeItem(KEY)
  })
})
