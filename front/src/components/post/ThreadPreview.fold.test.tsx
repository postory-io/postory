/** The preview folds an X long post the way X's timeline does, and expands it in place. */
import { describe, expect, test } from "vitest"
import userEvent from "@testing-library/user-event"

import { renderWithProviders, screen } from "@/test/render"
import { ThreadPreview } from "./ThreadPreview"

const long = Array.from({ length: 120 }, (_, i) => `word${i}`).join(" ")

describe("ThreadPreview network fold", () => {
  test("X long post: cut with … and Show more, expands and collapses in place", async () => {
    renderWithProviders(
      <ThreadPreview parts={[{ content: long, media: [] }]} platform="x" userName="alice" alwaysExpanded />,
    )
    const button = screen.getByTestId("preview-show-more")
    expect(button).toHaveTextContent("Show more")
    expect(screen.queryByText(long)).toBeNull()
    expect(screen.getByText(/…$/)).toBeInTheDocument()
    await userEvent.click(button)
    expect(screen.getByText(long)).toBeInTheDocument()
    expect(button).toHaveTextContent("Show less")
    await userEvent.click(button)
    expect(screen.queryByText(long)).toBeNull()
  })

  test("X post within 280 and Bluesky/Threads posts show whole", () => {
    const { unmount } = renderWithProviders(
      <ThreadPreview parts={[{ content: "a".repeat(280), media: [] }]} platform="x" alwaysExpanded />,
    )
    expect(screen.queryByTestId("preview-show-more")).toBeNull()
    unmount()
    renderWithProviders(
      <ThreadPreview parts={[{ content: long.slice(0, 300), media: [] }]} platform="bluesky" alwaysExpanded />,
    )
    expect(screen.queryByTestId("preview-show-more")).toBeNull()
  })
})
