import { describe, expect, test } from "vitest"

import { calendarPostItem } from "@/test/factories"
import { renderWithProviders, screen } from "@/test/render"

import { CardStatusBadge } from "./CardStatusBadge"

describe("CardStatusBadge", () => {
  test("a TikTok upload delivered to the inbox reads as sent there, as the post peek's account rows show it", () => {
    renderWithProviders(
      <CardStatusBadge item={calendarPostItem({ status: "published", tiktokInbox: true })} isDraft={false} overdue={false} />,
    )
    expect(screen.getByText("Sent to your TikTok inbox")).toBeInTheDocument()
    expect(screen.queryByText("Published")).toBeNull()
  })

  test("a publishing TikTok row reads Publishing: an inbox upload no longer waits", () => {
    renderWithProviders(
      <CardStatusBadge item={calendarPostItem({ status: "publishing" })} isDraft={false} overdue={false} />,
    )
    expect(screen.getByText("Publishing")).toBeInTheDocument()
  })
})
