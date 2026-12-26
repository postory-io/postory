import { describe, expect, it } from "vitest"

import { IsMobileOverrideProvider } from "@/hooks/useIsMobile"
import { renderWithProviders, screen, userEvent } from "@/test/render"
import { Button } from "./button"
import {
  ResponsiveDropdown,
  ResponsiveDropdownContent,
  ResponsiveDropdownItem,
  ResponsiveDropdownTrigger,
} from "./responsive-dropdown"

const menu = (mobile: boolean, own: boolean) => (
  <IsMobileOverrideProvider value={mobile}>
    <ResponsiveDropdown>
      <ResponsiveDropdownTrigger asChild={own}>
        {own ? <Button data-testid="own">More</Button> : "More"}
      </ResponsiveDropdownTrigger>
      <ResponsiveDropdownContent title="Actions">
        <ResponsiveDropdownItem>Archive</ResponsiveDropdownItem>
      </ResponsiveDropdownContent>
    </ResponsiveDropdown>
  </IsMobileOverrideProvider>
)

describe("ResponsiveDropdownTrigger", () => {
  it.each([true, false])("on a phone it says that it opens a drawer and whether it is open (own button: %s)", async (own) => {
    renderWithProviders(menu(true, own))
    const trigger = screen.getByRole("button", { name: "More" })
    expect(trigger).toHaveAttribute("aria-haspopup", "dialog")
    expect(trigger).toHaveAttribute("aria-expanded", "false")

    await userEvent.setup().click(trigger)
    expect(trigger).toHaveAttribute("aria-expanded", "true")
    expect(await screen.findByText("Archive")).toBeInTheDocument()
  })

  it.each([true, false])("keeps its button's own focus ring (phone: %s)", (mobile) => {
    renderWithProviders(menu(mobile, true))
    const trigger = screen.getByTestId("own")
    expect(trigger).toHaveClass("focus-visible:ring-[3px]")
    expect(trigger).not.toHaveClass("focus-visible:ring-0")
  })
})
