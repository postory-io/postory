import { afterEach, expect, it, vi } from "vitest"
import { fireEvent, renderWithProviders, screen } from "@/test/render"
import { makeVideoMedia } from "@/test/factories/posts"
import { MediaTile } from "./MediaTile"

afterEach(() => vi.restoreAllMocks())

it("leaves the midpoint at zero on first Play, then preserves position and button focus on pause/resume", () => {
  const play = vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(function (this: HTMLVideoElement) {
    Object.defineProperty(this, "paused", { configurable: true, value: false })
    this.dispatchEvent(new Event("play"))
    return Promise.resolve()
  })
  const pause = vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(function (this: HTMLVideoElement) {
    Object.defineProperty(this, "paused", { configurable: true, value: true })
    this.dispatchEvent(new Event("pause"))
  })
  renderWithProviders(<MediaTile item={makeVideoMedia(1000, { durationSeconds: 30 })} player />)
  const video = screen.getByTestId("media-video") as HTMLVideoElement
  const button = screen.getByTestId("media-play")
  video.currentTime = 15
  expect(video.muted).toBe(true)
  button.focus()
  fireEvent.click(button)
  expect(video.currentTime).toBe(0)
  expect(video.muted).toBe(false)
  expect(video).toHaveAttribute("controls")
  expect(button).toHaveFocus()
  expect(screen.queryByTestId("media-play")).toBeNull()
  video.currentTime = 8
  fireEvent.click(button)
  expect(pause).toHaveBeenCalledTimes(1)
  expect(button).toHaveAccessibleName(/^Play /)
  video.muted = true
  fireEvent.click(button)
  expect(video.currentTime).toBe(8)
  expect(video.muted).toBe(true)
  expect(play).toHaveBeenCalledTimes(2)
  expect(button).toHaveFocus()
  expect(screen.getAllByRole("button")).toHaveLength(1)
})

it("retains noninteractive thumbnail rendering and its outer opener", () => {
  const open = vi.fn()
  const { container } = renderWithProviders(<MediaTile item={makeVideoMedia(1000)} onOpen={open} />)
  expect(container.querySelector("[data-video-player]")).toBeNull()
  expect(screen.getByTestId("media-video")).not.toHaveAttribute("controls")
  fireEvent.click(screen.getByRole("button", { name: /Open preview/ }))
  expect(open).toHaveBeenCalledTimes(1)
})

it("draws a new <video> for a cover that arrives later, so a source swap can't leave it broken", () => {
  const item = makeVideoMedia(1000, { durationSeconds: 30 })
  const { rerender } = renderWithProviders(<MediaTile item={item} player />)
  const first = screen.getByTestId("media-video")
  fireEvent.error(first)
  expect(screen.queryByTestId("media-video")).toBeNull()
  rerender(<MediaTile item={item} player poster="https://cdn.test/cover.png" />)
  const covered = screen.getByTestId("media-video")
  expect(covered).not.toBe(first)
  expect(covered).toHaveAttribute("poster", "https://cdn.test/cover.png")
  expect(covered).toHaveAttribute("src", item.publicUrl)
})
