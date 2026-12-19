/** Stage 5: which suggestions the assistant column offers, and Try again's ask. */
import { describe, expect, test } from "vitest"
import { assistantSuggestions } from "./useComposerAssistantFlow"
import { retryInstruction } from "./useComposerAssistant"

const base = { empty: false, selection: "", isThread: false, channelCount: 1, misfitCount: 0 }

describe("assistantSuggestions", () => {
  test("an empty post gets the three starters", () => {
    expect(assistantSuggestions({ ...base, empty: true })).toEqual(["write_about", "from_link", "thread_about"])
  })

  test("a selection gets actions on just that text, a thread none (it reads no selection)", () => {
    expect(assistantSuggestions({ ...base, selection: "the hook" }))
      .toEqual(["selection_rewrite", "selection_shorten", "selection_fix"])
    expect(assistantSuggestions({ ...base, selection: "the hook", isThread: true })).toEqual([])
  })

  test("Adapt for each channel only when the copy does not fit some of several channels", () => {
    expect(assistantSuggestions({ ...base, channelCount: 2, misfitCount: 1 })).toEqual(["adapt_each"])
    expect(assistantSuggestions({ ...base, channelCount: 2, misfitCount: 0 })).toEqual([])
    expect(assistantSuggestions({ ...base, channelCount: 1, misfitCount: 1 })).toEqual([])
  })
})

describe("retryInstruction", () => {
  test("asks for a version unlike the one shown, within the instruction cap", () => {
    expect(retryInstruction("Improve this post.", "Shown"))
      .toBe('Improve this post.\n\nTry again: write a different version from this one:\n"""\nShown\n"""')
    const long = retryInstruction("Improve this post.", "x".repeat(4000))
    expect(long).toBe("Improve this post.\n\nTry again: write a different version from your last one.")
  })
})
