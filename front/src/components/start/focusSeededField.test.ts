import { afterEach, describe, expect, it } from "vitest"
import { waitFor } from "@testing-library/react"

import { focusSeededField } from "./focusSeededField"

const box = () => document.getElementById("box")!
const field = () => box().querySelector("textarea")

function mountField(value: string) {
  const textarea = document.createElement("textarea")
  textarea.value = value
  box().replaceChildren(textarea)
  return textarea
}

let stop: (() => void) | null = null
afterEach(() => {
  stop?.()
  document.body.replaceChildren()
})

describe("focusSeededField", () => {
  it("focuses a field that mounts after the seed, caret at the end", async () => {
    document.body.innerHTML = '<div id="box"></div>'
    stop = focusSeededField(field)
    const textarea = mountField("/fix-format hello")
    await waitFor(() => expect(document.activeElement).toBe(textarea))
    expect(textarea.selectionStart).toBe(textarea.value.length)
  })

  it("follows a field swapped for a new one", async () => {
    document.body.innerHTML = '<div id="box"></div>'
    const first = mountField("hello")
    stop = focusSeededField(field)
    await waitFor(() => expect(document.activeElement).toBe(first))
    const second = mountField("hello")
    await waitFor(() => expect(document.activeElement).toBe(second))
  })

  it("leaves the focus where the user put it", async () => {
    document.body.innerHTML = '<div id="box"></div><input id="other" />'
    const first = mountField("hello")
    stop = focusSeededField(field)
    await waitFor(() => expect(document.activeElement).toBe(first))
    window.dispatchEvent(new Event("pointerdown"))
    const other = document.getElementById("other") as HTMLInputElement
    other.focus()
    mountField("hello")
    await new Promise((r) => setTimeout(r, 20))
    expect(document.activeElement).toBe(other)
  })
})
