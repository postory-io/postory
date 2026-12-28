import { createIntl } from "react-intl"
import { describe, expect, it } from "vitest"

import type { AiVideoModels } from "@/services/aiVideos"

import { promptWithSkills, referencePickRefusal, referenceRefusal } from "./mediaAiEdit"

const intl = createIntl({ locale: "en", messages: {} })

const catalogue = {
  default_model: "grok-imagine-lite",
  models: [
    { id: "grok-imagine-lite", takes_reference_video: false, max_reference_seconds: 0 },
    { id: "seedance-2.6", takes_reference_video: true, max_reference_videos: 3, max_reference_seconds: 15 },
  ],
} as unknown as AiVideoModels

describe("references", () => {
  it("says why a clip of unknown length is no reference", () => {
    expect(referenceRefusal(null, null, intl)).toContain("length is unknown")
    expect(referenceRefusal(15, null, intl)).toBeNull()
  })

  it("refuses a pick past the model's seconds together, a held one, and a file that isn't a video", () => {
    const seedance = catalogue.models[1]
    const held = [{ id: "v1", url: "u1", seconds: 6 }, { id: "v2", url: "u2", seconds: 5 }]
    const next = { id: "v3", media_type: "video", duration_seconds: 4 }
    expect(referencePickRefusal(next, seedance, intl, held, [])).toBeNull()
    expect(referencePickRefusal({ ...next, duration_seconds: 5 }, seedance, intl, held, []))
      .toBe("Together the reference videos run over 15 s. Pick a shorter one.")
    expect(referencePickRefusal(next, seedance, intl, held.slice(0, 1), [{ duration_seconds: 6 }]))
      .toBe("Together the reference videos run over 15 s. Pick a shorter one.")
    expect(referencePickRefusal({ ...next, id: "v1" }, seedance, intl, held, [])).toBe("This video is already added.")
    expect(referencePickRefusal({ id: "a", media_type: "audio" }, seedance, intl, held, [])).toBe("Pick a video.")
  })
})

describe("promptWithSkills", () => {
  it("adds the user's own skills not typed already, never the router's", () => {
    expect(promptWithSkills("/noir a cat", [{ slug: "noir" }, { slug: "slow", auto: false }, { slug: "x", auto: true }])).toBe("/slow /noir a cat")
    expect(promptWithSkills("a cat", null)).toBe("a cat")
  })
})
