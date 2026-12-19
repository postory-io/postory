import { vi } from "vitest"
import { applyStyle } from "@/components/post/composerTextInput"

/** A composer box: a textarea in the modal, its value written as a controlled input would keep it. */
function box(value: string, start: number, end = start) {
  const modal = document.createElement("div")
  modal.setAttribute("data-testid", "composer-modal")
  const area = document.createElement("textarea")
  area.value = value
  modal.appendChild(area)
  document.body.appendChild(modal)
  area.setSelectionRange(start, end)
  return area
}

describe("applyStyle", () => {
  beforeEach(() => {
    document.body.innerHTML = ""
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => {
      cb(0)
      return 0
    })
  })
  afterEach(() => vi.restoreAllMocks())

  it("with the caret at a word's end, styles the word and leaves a caret after it", () => {
    const area = box("hello", 5)
    applyStyle(area, "bold")
    expect(area.value).toBe("𝗵𝗲𝗹𝗹𝗼")
    expect(area.selectionStart).toBe(area.value.length)
    expect(area.selectionEnd).toBe(area.value.length)
  })

  it("with the caret mid-word, keeps a caret at the same place in the styled word", () => {
    const area = box("say hello now", 6) // he|llo
    applyStyle(area, "italic")
    expect(area.value).toBe("say 𝘩𝘦𝘭𝘭𝘰 now")
    expect(area.selectionStart).toBe(area.selectionEnd)
    expect(area.value.slice(0, area.selectionStart)).toBe("say 𝘩𝘦")
  })

  it("toggling bold off maps the caret back into plain text", () => {
    const bold = "𝗵𝗲𝗹𝗹𝗼 world"
    const area = box(bold, "𝗵𝗲𝗹".length)
    applyStyle(area, "bold")
    expect(area.value).toBe("hello world")
    expect(area.selectionStart).toBe(3)
    expect(area.selectionEnd).toBe(3)
  })

  it("underline with the caret at the end puts it after the last combining mark", () => {
    const area = box("ab", 2)
    applyStyle(area, "underline")
    expect(area.value).toBe("a̲b̲")
    expect(area.selectionStart).toBe(4)
    expect(area.selectionEnd).toBe(4)
  })

  it("a caret on no word changes nothing", () => {
    const area = box("x ", 2)
    applyStyle(area, "bold")
    expect(area.value).toBe("x ")
  })

  it("a selection is styled and stays selected", () => {
    const area = box("hello world", 6, 11)
    applyStyle(area, "bold")
    expect(area.value).toBe("hello 𝘄𝗼𝗿𝗹𝗱")
    expect(area.value.slice(area.selectionStart, area.selectionEnd)).toBe("𝘄𝗼𝗿𝗹𝗱")
  })
})
