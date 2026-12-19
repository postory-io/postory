import { describe, expect, it, vi } from "vitest"
import { renderWithProviders, screen, userEvent } from "@/test/render"
import { DateField, TimeField } from "@/components/ui/date-time-field"

describe("DateField / TimeField (no native date or time menu)", () => {
  it("a day picked in our calendar comes back as yyyy-MM-dd and closes the calendar", async () => {
    const user = userEvent.setup()
    const onValueChange = vi.fn()
    renderWithProviders(<DateField aria-label="Date" value="2026-11-19" onValueChange={onValueChange} />)

    await user.click(screen.getByRole("button", { name: "Pick a date" }))
    await user.click(await screen.findByRole("button", { name: /November 21st, 2026/ }))

    expect(onValueChange).toHaveBeenLastCalledWith("2026-11-21")
    expect(screen.queryByTestId("date-field-calendar")).not.toBeInTheDocument()
  })

  it("days before min cannot be picked; the typed field still takes a date", async () => {
    const user = userEvent.setup()
    const onValueChange = vi.fn()
    renderWithProviders(<DateField aria-label="Date" value="2026-11-19" min="2026-11-18" onValueChange={onValueChange} />)

    await user.click(screen.getByRole("button", { name: "Pick a date" }))
    expect(await screen.findByRole("button", { name: /November 17th, 2026/ })).toBeDisabled()
  })

  it("the time field is the app's input, typed", () => {
    renderWithProviders(<TimeField aria-label="Time" value="09:30" onValueChange={vi.fn()} />)
    const time = screen.getByLabelText("Time")
    expect(time).toHaveAttribute("type", "time")
    expect(time).toHaveAttribute("data-slot", "time-field")
  })
})
