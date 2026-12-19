import { describe, expect, it } from "vitest"

import { editorSelection } from "./useComposerAssistant"

describe("editorSelection", () => {
  it("is the editor's highlighted text, trimmed", () => {
    expect(editorSelection({ value: "first old line last", selectionStart: 5, selectionEnd: 15 })).toBe("old line")
  })

  it("is empty once the highlight collapsed — text replaced in code — or with no editor", () => {
    const replaced = "a wholly new post"
    expect(editorSelection({ value: replaced, selectionStart: replaced.length, selectionEnd: replaced.length })).toBe("")
    expect(editorSelection(null)).toBe("")
  })
})
