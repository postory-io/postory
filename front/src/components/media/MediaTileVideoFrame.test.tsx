/** A library video's tile: its midpoint frame, and a muted play under the mouse. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { act, renderWithProviders, userEvent } from "@/test/render"
import type { MediaAsset } from "@/services/mediaLibrary"

import { MediaTile } from "./MediaTile"
import { MediaTileVideoFrame } from "./MediaTileVideoFrame"

const play = vi.fn<HTMLMediaElement["play"]>()
const pause = vi.fn<HTMLMediaElement["pause"]>()
const Observer = globalThis.IntersectionObserver

beforeEach(() => {
  // The tile is on screen at once: the video mounts.
  globalThis.IntersectionObserver = class {
    constructor(private readonly callback: IntersectionObserverCallback) {}
    observe() { this.callback([{ isIntersecting: true } as IntersectionObserverEntry], this as never) }
    unobserve() {} disconnect() {} takeRecords() { return [] }
    root = null; rootMargin = ""; thresholds = []
  } as never
  play.mockResolvedValue(undefined)
  vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(function (this: HTMLMediaElement) {
    Object.defineProperty(this, "paused", { configurable: true, value: false })
    return play()
  })
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(function (this: HTMLMediaElement) {
    Object.defineProperty(this, "paused", { configurable: true, value: true })
    pause()
  })
})

afterEach(() => {
  globalThis.IntersectionObserver = Observer
  vi.restoreAllMocks()
  play.mockReset()
  pause.mockReset()
})

const clip = (over: Partial<MediaAsset> = {}): MediaAsset => ({
  id: "v1", url: "https://cdn.test/u/library/clip.mp4", media_type: "video", mime_type: "video/mp4", file_size: 4096,
  file_name: "clip.mp4", created_at: "2026-11-20T10:00:00Z", used_in_posts: 0, duration_seconds: 60, ...over,
})

describe("MediaTileVideoFrame", () => {
  it("draws the frame at the midpoint of a known length", () => {
    const { container } = renderWithProviders(<MediaTileVideoFrame url="https://cdn.test/a.mp4" durationSeconds={20} />)
    const video = container.querySelector("video")!
    expect(video.getAttribute("src")).toBe("https://cdn.test/a.mp4#t=10.00")
    expect(video.getAttribute("preload")).toBe("metadata")
    expect(video.muted).toBe(true)
  })

  it("seeks to the file's own midpoint when the length is unknown", () => {
    const { container } = renderWithProviders(<MediaTileVideoFrame url="https://cdn.test/a.mp4" />)
    const video = container.querySelector("video")!
    expect(video.getAttribute("src")).toBe("https://cdn.test/a.mp4")
    Object.defineProperty(video, "duration", { configurable: true, value: 42 })
    video.dispatchEvent(new Event("loadedmetadata"))
    expect(video.currentTime).toBe(21)
  })

  it("plays muted while the mouse is over the tile and goes back to the midpoint after", async () => {
    const { container } = renderWithProviders(<ul><MediaTile asset={clip()} selected={false} order={0} deleting={false}
      deleteFailed={false} onToggle={() => undefined} onRetryDelete={() => undefined} /></ul>)
    const tile = container.querySelector("[data-media-thumbnail]")!
    const video = container.querySelector("video")!
    const badge = container.querySelector("[data-testid=media-tile-video-state]")!
    await userEvent.hover(tile)
    expect(play).toHaveBeenCalledTimes(1)
    expect(video.muted).toBe(true)
    expect(video).toHaveAttribute("data-playing", "true")
    // Hover alone is no playback: the badge waits for the video's own event.
    expect(badge).toHaveAttribute("data-state", "paused")
    await act(async () => { video.dispatchEvent(new Event("playing")) })
    expect(badge).toHaveAttribute("data-state", "playing")
    video.currentTime = 44
    await userEvent.unhover(tile)
    expect(pause).toHaveBeenCalledTimes(1)
    expect(video.currentTime).toBe(30)
    expect(video).not.toHaveAttribute("data-playing")
    await act(async () => { video.dispatchEvent(new Event("pause")) })
    expect(badge).toHaveAttribute("data-state", "paused")
  })
})
