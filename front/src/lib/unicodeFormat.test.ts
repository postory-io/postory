import { describe, expect, it } from "vitest"
import { hasStyle, plainText, toggleSelectionStyle, toggleStyle } from "@/lib/unicodeFormat"

describe("toggleStyle", () => {
  it("makes letters and digits Sans-Serif Bold, and keeps punctuation and spaces", () => {
    expect(toggleStyle("Hi, 2026!", "bold")).toBe("𝗛𝗶, 𝟮𝟬𝟮𝟲!")
  })

  it("makes letters Sans-Serif Italic and keeps digits plain (they have no italic form)", () => {
    expect(toggleStyle("Go 4 it", "italic")).toBe("𝘎𝘰 4 𝘪𝘵")
  })

  it("underlines every character but a line break with a combining low line", () => {
    expect(toggleStyle("ab\nc", "underline")).toBe("a̲b̲\nc̲")
  })

  it("takes a style off when the text already has it everywhere", () => {
    expect(toggleStyle(toggleStyle("Bold 1", "bold"), "bold")).toBe("Bold 1")
    expect(toggleStyle(toggleStyle("Lean", "italic"), "italic")).toBe("Lean")
    expect(toggleStyle(toggleStyle("Line", "underline"), "underline")).toBe("Line")
  })

  it("adds a style to a selection that has it only in part", () => {
    expect(toggleStyle("𝗛i", "bold")).toBe("𝗛𝗶")
  })

  it("combines bold and italic, and takes one off leaving the other", () => {
    const both = toggleStyle(toggleStyle("Ab", "bold"), "italic")
    expect(both).toBe("𝘼𝙗")
    expect(toggleStyle(both, "bold")).toBe("𝘈𝘣")
    expect(toggleStyle(both, "italic")).toBe("𝗔𝗯")
  })

  it("keeps an underline when bold is toggled", () => {
    expect(toggleStyle(toggleStyle("ab", "underline"), "bold")).toBe("𝗮̲𝗯̲")
  })

  it("leaves text with nothing to style unchanged", () => {
    expect(toggleStyle("— 🙂 —", "bold")).toBe("— 🙂 —")
    expect(toggleStyle("Привіт", "italic")).toBe("Привіт")
  })
})

describe("hasStyle and plainText", () => {
  it("reads whether every styleable character has the style", () => {
    expect(hasStyle("𝗛𝗶!", "bold")).toBe(true)
    expect(hasStyle("𝗛i", "bold")).toBe(false)
    expect(hasStyle("!!", "bold")).toBe(false)
  })

  it("gives the plain text back from any mix of styles", () => {
    expect(plainText("𝘼𝙗 𝟭 c̲")).toBe("Ab 1 c")
  })
})

describe("toggleSelectionStyle", () => {
  it("styles only the selection and selects the result", () => {
    const result = toggleSelectionStyle("say hello now", 4, 9, "bold")
    expect(result.text).toBe("say 𝗵𝗲𝗹𝗹𝗼 now")
    expect(result.text.slice(result.start, result.end)).toBe("𝗵𝗲𝗹𝗹𝗼")
  })

  it("toggles back on the selection it returned", () => {
    const once = toggleSelectionStyle("say hello now", 4, 9, "bold")
    const twice = toggleSelectionStyle(once.text, once.start, once.end, "bold")
    expect(twice.text).toBe("say hello now")
  })

  it("carries the last character's underline with the selection", () => {
    const underlined = toggleSelectionStyle("ab cd", 0, 2, "underline")
    expect(underlined.text).toBe("a̲b̲ cd")
    // A selection that stops before the trailing U+0332 still takes it along.
    const off = toggleSelectionStyle(underlined.text, 0, 3, "underline")
    expect(off.text).toBe("ab cd")
  })

  it("changes nothing without a selection", () => {
    expect(toggleSelectionStyle("abc", 1, 1, "bold")).toEqual({ text: "abc", start: 1, end: 1 })
  })
})
