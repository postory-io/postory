import { describe, expect, it } from "vitest"

import { renderWithProviders, screen } from "@/test/render"
import { Sheet, SheetContent, SheetDescription, SheetTitle } from "./sheet"

function open(hideCloseButton: boolean) {
  return (
    <Sheet open>
      <SheetContent hideCloseButton={hideCloseButton}>
        <SheetTitle>Connect Instagram via Facebook with a long title</SheetTitle>
        <SheetDescription>body</SheetDescription>
      </SheetContent>
    </Sheet>
  )
}

describe("SheetTitle", () => {
  it("keeps clear of the close button, and takes the width when there is none", () => {
    const { unmount } = renderWithProviders(open(false))
    expect(screen.getByRole("heading", { name: /Connect Instagram/ })).toHaveClass("pr-8")
    unmount()
    renderWithProviders(open(true))
    expect(screen.getByRole("heading", { name: /Connect Instagram/ })).not.toHaveClass("pr-8")
  })
})
