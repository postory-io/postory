import { createRef } from "react"
import { afterEach, describe, expect, it, vi } from "vitest"
import { act, fireEvent, renderWithProviders, screen, waitFor } from "@/test/render"

import { VideoPlayer } from "./video-player"

afterEach(() => vi.restoreAllMocks())

describe("VideoPlayer", () => {
  it("keeps native attributes, sources, ref, sizing and callback currentTarget on the actual video", () => {
    const ref = createRef<HTMLVideoElement>()
    const metadata = vi.fn()
    const play = vi.fn()
    const error = vi.fn()
    renderWithProviders(<VideoPlayer ref={ref} data-testid="native" className="object-contain" style={{ height: 240 }}
      wrapperClassName="w-fit" wrapperStyle={{ width: 320 }} autoPlay loop muted playsInline poster="/poster.jpg"
      onLoadedMetadata={(event) => metadata(event.currentTarget)} onPlay={(event) => play(event.currentTarget)}
      onError={(event) => error(event.currentTarget)}><source src="/one.mp4" type="video/mp4" /></VideoPlayer>)
    const video = screen.getByTestId("native")
    expect(ref.current).toBe(video)
    expect(video).toHaveAttribute("controls")
    expect(video).toHaveAttribute("autoplay")
    expect(video).toHaveAttribute("loop")
    expect(video).toHaveAttribute("playsinline")
    expect(video).toHaveClass("object-contain")
    expect(video).toHaveStyle({ height: "240px" })
    expect(video.parentElement).toHaveStyle({ width: "320px" })
    expect(video.querySelector("source")).toHaveAttribute("src", "/one.mp4")
    fireEvent.loadedMetadata(video)
    fireEvent.play(video)
    fireEvent.error(video)
    expect(metadata).toHaveBeenCalledWith(video)
    expect(play).toHaveBeenCalledWith(video)
    expect(error).toHaveBeenCalledWith(video)
  })

  it("calls play in the gesture and changes state only from native events, retaining focus", () => {
    const prepare = vi.fn((video: HTMLVideoElement) => { video.muted = false })
    const play = vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(function (this: HTMLVideoElement) {
      expect(prepare).toHaveBeenCalledWith(this)
      return Promise.resolve()
    })
    const pause = vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {})
    renderWithProviders(<VideoPlayer src="/one.mp4" onBeforePlay={prepare} />)
    const button = screen.getByRole("button", { name: "Play video" })
    const video = button.parentElement!.querySelector("video")!
    button.focus()
    fireEvent.click(button)
    expect(play).toHaveBeenCalledTimes(1)
    expect(button).toHaveAccessibleName("Play video")
    Object.defineProperty(video, "paused", { configurable: true, value: false })
    fireEvent.play(video)
    expect(button).toHaveAccessibleName("Pause video")
    expect(button).toHaveFocus()
    video.currentTime = 4
    fireEvent.click(button)
    expect(pause).toHaveBeenCalledTimes(1)
    expect(video.currentTime).toBe(4)
    Object.defineProperty(video, "paused", { configurable: true, value: true })
    fireEvent.pause(video)
    expect(button).toHaveAccessibleName("Play video")
    fireEvent.play(video)
    fireEvent.ended(video)
    expect(button).toHaveAccessibleName("Play video")
    expect(screen.getByTestId("video-player-toggle")).toBe(button)
    expect(button).toHaveFocus()
  })

  it("handles rejected and synchronous failed play as a retry, without assuming playback started", async () => {
    const play = vi.spyOn(HTMLMediaElement.prototype, "play")
      .mockRejectedValueOnce(new DOMException("Blocked", "NotAllowedError"))
      .mockImplementationOnce(() => { throw new Error("Unavailable") })
      .mockResolvedValue(undefined)
    renderWithProviders(<VideoPlayer src="/one.mp4" initialPlayTestId="first-play" />)
    const button = screen.getByTestId("first-play")
    fireEvent.click(button)
    await waitFor(() => expect(button).toHaveAccessibleName("Play video"))
    fireEvent.click(button)
    expect(button).toHaveAccessibleName("Play video")
    fireEvent.click(button)
    expect(play).toHaveBeenCalledTimes(3)
    fireEvent.play(button.parentElement!.querySelector("video")!)
    expect(button).toHaveAccessibleName("Pause video")
    expect(button).toHaveAttribute("data-testid", "video-player-toggle")
  })

  it("resets native source and source-child UI state, and ignores an earlier play rejection", async () => {
    let reject!: (error: Error) => void
    vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementationOnce(() => new Promise((_, no) => { reject = no }))
    const { rerender } = renderWithProviders(<VideoPlayer src="/one.mp4" />)
    const button = screen.getByTestId("video-player-toggle")
    fireEvent.click(button)
    fireEvent.play(button.parentElement!.querySelector("video")!)
    rerender(<VideoPlayer src="/two.mp4" />)
    expect(button).toHaveAccessibleName("Play video")
    fireEvent.play(button.parentElement!.querySelector("video")!)
    reject(new Error("Old request"))
    await waitFor(() => expect(button).toHaveAccessibleName("Pause video"))
    rerender(<VideoPlayer><source src="/three.mp4" /></VideoPlayer>)
    expect(button).toHaveAccessibleName("Play video")
    fireEvent.play(button.parentElement!.querySelector("video")!)
    rerender(<VideoPlayer><source src="/four.mp4" /></VideoPlayer>)
    expect(button).toHaveAccessibleName("Play video")
  })

  it("shows one central button on iOS: ours to start, then the native controls alone", () => {
    vi.stubGlobal("CSS", { supports: (property: string) => property === "-webkit-touch-callout" })
    renderWithProviders(<VideoPlayer src="/one.mp4" data-testid="native" />)
    const video = screen.getByTestId("native")
    expect(video).not.toHaveAttribute("controls")
    expect(screen.getByRole("button", { name: "Play video" })).toBeInTheDocument()
    fireEvent.play(video)
    expect(video).toHaveAttribute("controls")
    expect(screen.queryByRole("button")).not.toBeInTheDocument()
    fireEvent.pause(video)
    expect(screen.queryByRole("button")).not.toBeInTheDocument()
    vi.unstubAllGlobals()
  })

  it("is quiet while it plays untouched: a tap on the picture or a mouse move wakes it for a moment, a pause ends it", () => {
    vi.useFakeTimers()
    try {
      vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined)
      renderWithProviders(<VideoPlayer src="/one.mp4" data-testid="native" />)
      const video = screen.getByTestId("native")
      const root = video.parentElement!
      const button = screen.getByTestId("video-player-toggle")
      expect(root).not.toHaveAttribute("data-video-quiet")
      fireEvent.pointerMove(video)
      fireEvent.click(button)
      fireEvent.play(video)
      // Started by our button: clear at once, though the mouse has just moved.
      expect(root).toHaveAttribute("data-video-quiet")
      expect(button).toHaveClass("[@media(hover:none)]:opacity-0", "[@media(hover:none)]:pointer-events-none")
      fireEvent.pointerUp(video, { pointerType: "touch" })
      // Not yet: the button must not be under the finger for that same tap.
      expect(root).toHaveAttribute("data-video-quiet")
      act(() => { vi.advanceTimersByTime(100) })
      expect(root).not.toHaveAttribute("data-video-quiet")
      expect(button).not.toHaveClass("[@media(hover:none)]:opacity-0")
      act(() => { vi.advanceTimersByTime(3000) })
      expect(root).toHaveAttribute("data-video-quiet")
      fireEvent.pointerMove(video)
      expect(root).not.toHaveAttribute("data-video-quiet")
      act(() => { vi.advanceTimersByTime(3000) })
      fireEvent.pause(video)
      expect(root).not.toHaveAttribute("data-video-quiet")
    } finally {
      vi.useRealTimers()
    }
  })

  it("contains control clicks, native clicks and seeking keys while allowing Escape to close the viewer", () => {
    const click = vi.fn()
    const key = vi.fn()
    vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined)
    renderWithProviders(<div onClick={click} onKeyDown={(event) => key(event.key)}><VideoPlayer src="/one.mp4" /></div>)
    const button = screen.getByRole("button", { name: "Play video" })
    fireEvent.click(button)
    fireEvent.click(button.parentElement!.querySelector("video")!)
    fireEvent.keyDown(button, { key: "ArrowRight" })
    expect(click).not.toHaveBeenCalled()
    expect(key).not.toHaveBeenCalled()
    fireEvent.keyDown(button, { key: "Escape" })
    expect(key).toHaveBeenCalledWith("Escape")
  })
})
