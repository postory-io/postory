import { createIntl } from "react-intl"
import { describe, expect, it } from "vitest"

import type { AiVideoModel } from "@/services/aiVideos"

import { referenceAudioRefusal } from "./aiVideoText"

const intl = createIntl({ locale: "en", messages: {} })
/** A model that follows audio, its limit from the catalogue (`max_reference_audio_seconds`). */
const model = { takes_reference_audio: true, max_reference_audio_seconds: 15 } as AiVideoModel

describe("referenceAudioRefusal (MP3 / WAV, 2 s up to the model's limit)", () => {
  it("takes an MP3 or a WAV of 2 to 15 seconds", () => {
    expect(referenceAudioRefusal({ media_type: "audio", mime_type: "audio/mpeg", duration_seconds: 6 }, intl, 0, [], model)).toBeNull()
    expect(referenceAudioRefusal({ media_type: "audio", mime_type: "audio/wav", duration_seconds: 15 }, intl, 0, [], model)).toBeNull()
  })

  it("refuses another type, M4A or OGG, and a length out of range", () => {
    expect(referenceAudioRefusal({ media_type: "video", mime_type: "video/mp4", duration_seconds: 6 }, intl, 0, [], model)).toBe("Pick an MP3 or a WAV file.")
    expect(referenceAudioRefusal({ media_type: "audio", mime_type: "audio/mp4", duration_seconds: 6 }, intl, 0, [], model)).toBe("Pick an MP3 or a WAV file.")
    expect(referenceAudioRefusal({ media_type: "audio", mime_type: "audio/ogg", duration_seconds: 6 }, intl, 0, [], model)).toBe("Pick an MP3 or a WAV file.")
    expect(referenceAudioRefusal({ media_type: "audio", mime_type: "audio/mpeg", duration_seconds: 1 }, intl, 0, [], model)).toBe("Pick audio 2 to 15 seconds long.")
    expect(referenceAudioRefusal({ media_type: "audio", mime_type: "audio/mpeg", duration_seconds: 40 }, intl, 0, [], model)).toBe("Pick audio 2 to 15 seconds long.")
    expect(referenceAudioRefusal({ media_type: "audio", mime_type: "audio/mpeg", duration_seconds: null }, intl, 0, [], model)).toBe("Pick audio 2 to 15 seconds long.")
  })
})

describe("a model with no audio limit known", () => {
  it("asks only for the least length", () => {
    expect(referenceAudioRefusal({ media_type: "audio", mime_type: "audio/mpeg", duration_seconds: 1 }, intl, 0, [], null)).toBe("Pick audio at least 2 seconds long.")
  })
})

describe("several reference audios (up to 3, 15 s together)", () => {
  it("refuses a file that takes the audio held and picked past 15 s together", () => {
    const beat = { media_type: "audio", mime_type: "audio/mpeg", duration_seconds: 6 }
    expect(referenceAudioRefusal(beat, intl, 9, [], model)).toBeNull()
    expect(referenceAudioRefusal(beat, intl, 10, [], model)).toBe("Together the audio runs over 15 s. Pick a shorter file.")
    expect(referenceAudioRefusal({ ...beat, id: "b1" }, intl, 4, ["b1"], model)).toBe("This audio is already added.")
  })
})
