import { afterEach, describe, expect, it } from "vitest"

import { act, renderWithProviders, screen, userEvent } from "@/test/render"
import { ResponsiveModal, ResponsiveModalContent, ResponsiveModalTitle } from "./responsive-modal"

const PHONE = 390
const PHONE_ON_ITS_SIDE = 844

const listeners = new Set<() => void>()
const matchMedia = window.matchMedia
const width = window.innerWidth

function setWidth(value: number) {
  Object.defineProperty(window, "innerWidth", { value, configurable: true })
}

/** The screen turned: the breakpoint's own listeners hear it. */
function turn(value: number) {
  setWidth(value)
  act(() => listeners.forEach((listener) => listener()))
}

function start(value: number) {
  setWidth(value)
  window.matchMedia = ((query: string) => ({
    matches: false,
    media: query,
    addEventListener: (_: string, listener: () => void) => listeners.add(listener),
    removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
    addListener: () => {},
    removeListener: () => {},
  })) as unknown as typeof window.matchMedia
}

afterEach(() => {
  window.matchMedia = matchMedia
  listeners.clear()
  setWidth(width)
})

const modal = (open: boolean, variant: "sheet" | "dialog") => (
  <ResponsiveModal open={open} variant={variant}>
    <ResponsiveModalContent data-testid="modal">
      <ResponsiveModalTitle>New skill</ResponsiveModalTitle>
      <input aria-label="Name" />
    </ResponsiveModalContent>
  </ResponsiveModal>
)

const surface = () => screen.getByTestId("modal").getAttribute("data-variant")

describe("ResponsiveModal when the screen turns", () => {
  it.each([
    ["dialog", PHONE, "drawer", PHONE_ON_ITS_SIDE, "dialog"],
    ["sheet", PHONE, "drawer", PHONE_ON_ITS_SIDE, "sheet"],
    ["dialog", PHONE_ON_ITS_SIDE, "dialog", PHONE, "drawer"],
    ["sheet", PHONE_ON_ITS_SIDE, "sheet", PHONE, "drawer"],
  ] as const)("a %s opened at %i px stays a %s with its text; opened again at %i px it is a %s", async (variant, from, first, to, next) => {
    start(from)
    // Mounted open, as the subscription login is: the width is not known on the first render.
    const { rerender } = renderWithProviders(modal(true, variant))
    expect(surface()).toBe(first)
    await userEvent.setup().type(screen.getByLabelText("Name"), "Launch post")

    turn(to)
    expect(surface()).toBe(first)
    expect(screen.getByLabelText("Name")).toHaveValue("Launch post")

    rerender(modal(false, variant))
    rerender(modal(true, variant))
    expect(surface()).toBe(next)
  })

  it("closed, it follows the screen, and opens on the one it finds", () => {
    start(PHONE_ON_ITS_SIDE)
    const { rerender } = renderWithProviders(modal(false, "dialog"))
    turn(PHONE)
    rerender(modal(true, "dialog"))
    expect(surface()).toBe("drawer")
  })
})
