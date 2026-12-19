import { describe, expect, test } from "vitest"

import { renderWithProviders, screen } from "@/test/render"
import type { CalendarMedia } from "@/types/calendar"

import { CardMediaBlock, CardMediaThumb } from "./CardMedia"

const photo = (url: string, o: Partial<CalendarMedia> = {}): CalendarMedia => ({ url, mediaType: "image", ...o })

describe("a TikTok photo delivery's cover", () => {
  test("the block marks the cover in its delivered place", () => {
    renderWithProviders(<CardMediaBlock media={[photo("https://cdn/a.jpg"), photo("https://cdn/b.jpg", { cover: true })]} />)
    const tiles = screen.getByTestId("card-media").children
    expect(tiles[0].querySelector("[data-testid=card-media-cover]")).toBeNull()
    expect(tiles[1].querySelector("[data-testid=card-media-cover]")).toHaveTextContent("Cover")
  })

  test("one photo, or a thumbnail that shows one, carries no label", () => {
    renderWithProviders(<CardMediaBlock media={[photo("https://cdn/a.jpg", { cover: true })]} />)
    expect(screen.queryByText("Cover")).toBeNull()
    renderWithProviders(<CardMediaThumb media={[photo("https://cdn/a.jpg"), photo("https://cdn/b.jpg", { cover: true })]} />)
    expect(screen.queryByText("Cover")).toBeNull()
  })
})
