/**
 * The "+ wait" between parts sets how long a thread pauses before a part goes
 * out. A preset or a custom number of minutes must reach the composer as
 * seconds inside the range the server stores (1 min .. 2 h), and "No wait"
 * must clear it — a wrong value is a thread that posts at the wrong time.
 */
import { describe, expect, test, vi } from "vitest"

import { renderWithProviders, screen, userEvent } from "@/test/render"

import { PartDelayControl } from "./PartDelayControl"

function renderControl(value: number | null = null) {
  const onChange = vi.fn()
  renderWithProviders(<PartDelayControl value={value} onChange={onChange} label="part 2" />)
  return { onChange }
}

describe("PartDelayControl", () => {
  test("unset it offers '+ wait' and names what the wait is before", () => {
    renderControl()
    expect(screen.getByRole("button", { name: "Wait before part 2" })).toHaveTextContent("+ wait")
  })

  test("a preset sets that many seconds", async () => {
    const { onChange } = renderControl()
    await userEvent.click(screen.getByTestId("part-delay-trigger"))
    await userEvent.click(screen.getByTestId("part-delay-preset-900"))
    expect(onChange).toHaveBeenCalledWith(900)
  })

  test("set, the trigger reads the wait", () => {
    renderControl(300)
    expect(screen.getByTestId("part-delay-trigger")).toHaveTextContent("Wait 5 min")
  })

  test("a custom number of minutes becomes seconds", async () => {
    const { onChange } = renderControl()
    await userEvent.click(screen.getByTestId("part-delay-trigger"))
    await userEvent.type(screen.getByTestId("part-delay-custom"), "90")
    await userEvent.click(screen.getByRole("button", { name: "Set" }))
    expect(onChange).toHaveBeenCalledWith(5400)
  })

  test("a custom wait past 2 hours cannot be set", async () => {
    const { onChange } = renderControl()
    await userEvent.click(screen.getByTestId("part-delay-trigger"))
    await userEvent.type(screen.getByTestId("part-delay-custom"), "121")
    expect(screen.getByRole("button", { name: "Set" })).toBeDisabled()
    expect(screen.getByText("1 to 120 minutes")).toBeInTheDocument()
    expect(onChange).not.toHaveBeenCalled()
  })

  test("'No wait' clears a set wait", async () => {
    const { onChange } = renderControl(3600)
    await userEvent.click(screen.getByTestId("part-delay-trigger"))
    await userEvent.click(screen.getByTestId("part-delay-clear"))
    expect(onChange).toHaveBeenCalledWith(null)
  })
})

describe("PartDelayControl on a part card's rail", () => {
  test("a clock, the wait as a short badge once set", () => {
    renderWithProviders(<PartDelayControl variant="rail" value={300} onChange={vi.fn()} label="part 2" />)
    const trigger = screen.getByRole("button", { name: "Wait before part 2: 5 min" })
    expect(trigger).toHaveTextContent("5m")
  })

  test("unset, the clock alone names what the wait is before", () => {
    renderWithProviders(<PartDelayControl variant="rail" value={null} onChange={vi.fn()} label="part 2" />)
    expect(screen.getByRole("button", { name: "Wait before part 2" })).toHaveTextContent("")
  })
})
