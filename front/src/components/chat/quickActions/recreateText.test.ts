import { createIntl } from "react-intl"
import { describe, expect, it } from "vitest"
import en from "@/locales/en.json"
import { recreateText } from "./recreateText"

const { formatMessage } = createIntl({ locale: "en", messages: en as Record<string, string> })

// The words a Recreate… puts in the composer (the held turn, not these words, makes it a Recreate).
describe("recreateText", () => {
  it("names the post by its number, and the model when one was picked", () => {
    expect(recreateText(formatMessage, 2)).toBe("Recreate post 2")
    expect(recreateText(formatMessage, 2, "Claude Sonnet")).toBe("Recreate post 2 with Claude Sonnet")
  })

  it("names every post when none is chosen", () => {
    expect(recreateText(formatMessage, 0)).toBe("Recreate all posts")
    expect(recreateText(formatMessage, 0, "GPT")).toBe("Recreate all posts with GPT")
  })

  it("names several ticked posts by their numbers", () => {
    expect(recreateText(formatMessage, [1, 3])).toBe("Recreate posts 1 and 3")
    expect(recreateText(formatMessage, [1, 2, 4], "GPT")).toBe("Recreate posts 1, 2, and 4 with GPT")
    expect(recreateText(formatMessage, [2])).toBe("Recreate post 2")
  })
})
