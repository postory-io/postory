/** Audio in Media: the tile face, the player and the row — play / pause, one at a time, the length. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { act, renderWithProviders, screen, userEvent } from "@/test/render"

import { AudioPlayer, AudioRow, AudioTileFace, AudioTilePlay } from "."

beforeEach(() => {
  // jsdom plays nothing: play / pause flip `paused` and fire the element's own events.
  vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(function (this: HTMLMediaElement) {
    Object.defineProperty(this, "paused", { configurable: true, value: false })
    this.dispatchEvent(new Event("play"))
    this.dispatchEvent(new Event("playing"))
    return Promise.resolve()
  })
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(function (this: HTMLMediaElement) {
    Object.defineProperty(this, "paused", { configurable: true, value: true })
    this.dispatchEvent(new Event("pause"))
  })
})

afterEach(() => vi.restoreAllMocks())

describe("AudioTileFace", () => {
  it("shows the name and the known length", () => {
    renderWithProviders(<AudioTileFace name="intro.mp3" durationSeconds={42} />)
    expect(screen.getByText("intro.mp3")).toBeInTheDocument()
    expect(screen.getByTestId("audio-duration")).toHaveTextContent("0:42")
  })

  it("shows no length when unknown, and only the mark at its smallest", () => {
    const { rerender } = renderWithProviders(<AudioTileFace name="intro.mp3" />)
    expect(screen.queryByTestId("audio-duration")).toBeNull()
    rerender(<AudioTileFace name="intro.mp3" durationSeconds={42} size="mark" />)
    expect(screen.queryByTestId("audio-duration")).toBeNull()
    expect(screen.getByText(/intro\.mp3/)).toHaveClass("sr-only")
  })
})

describe("AudioTilePlay", () => {
  it("plays and pauses without the tile's own click", async () => {
    const onTile = vi.fn()
    renderWithProviders(<div onClick={onTile}><AudioTilePlay src="https://cdn.test/a.mp3" name="a.mp3" /></div>)
    const button = screen.getByRole("button", { name: "Play a.mp3" })
    await userEvent.click(button)
    expect(button).toHaveAttribute("data-state", "playing")
    expect(button).toHaveAccessibleName("Pause a.mp3")
    await userEvent.click(button)
    expect(button).toHaveAttribute("data-state", "paused")
    expect(onTile).not.toHaveBeenCalled()
  })

  it("plays from the keyboard", async () => {
    renderWithProviders(<AudioTilePlay src="https://cdn.test/a.mp3" name="a.mp3" />)
    await userEvent.tab()
    await userEvent.keyboard(" ")
    expect(screen.getByTestId("audio-play")).toHaveAttribute("data-state", "playing")
  })

  it("plays one file at a time", async () => {
    renderWithProviders(<>
      <AudioTilePlay src="https://cdn.test/a.mp3" name="a.mp3" />
      <AudioRow src="https://cdn.test/b.mp3" name="b.mp3" />
    </>)
    await userEvent.click(screen.getByRole("button", { name: "Play a.mp3" }))
    await userEvent.click(screen.getByRole("button", { name: "Play b.mp3" }))
    expect(screen.getByRole("button", { name: "Play a.mp3" })).toHaveAttribute("data-state", "paused")
    expect(screen.getByRole("button", { name: "Pause b.mp3" })).toHaveAttribute("data-state", "playing")
  })
})

describe("AudioPlayer", () => {
  it("shows elapsed and total, and the file's own length when the library has none", async () => {
    const { container } = renderWithProviders(<AudioPlayer src="https://cdn.test/a.mp3" name="a.mp3" />)
    expect(screen.getByTestId("audio-duration")).toHaveTextContent("-:--")
    expect(screen.getByTestId("audio-seek")).toBeDisabled()
    const audio = container.querySelector("audio")!
    Object.defineProperty(audio, "duration", { configurable: true, value: 95 })
    await act(async () => { audio.dispatchEvent(new Event("loadedmetadata")) })
    expect(screen.getByTestId("audio-duration")).toHaveTextContent("1:35")
    audio.currentTime = 12
    await act(async () => { audio.dispatchEvent(new Event("timeupdate")) })
    expect(screen.getByTestId("audio-elapsed")).toHaveTextContent("0:12")
    expect(screen.getByTestId("audio-seek")).toHaveAttribute("aria-valuetext", "0:12 of 1:35")
  })

  it("says so when the file cannot play", async () => {
    const { container } = renderWithProviders(<AudioPlayer src="https://cdn.test/a.mp3" name="a.mp3" durationSeconds={10} variant="stage" />)
    await act(async () => { container.querySelector("audio")!.dispatchEvent(new Event("error")) })
    expect(screen.getByRole("alert")).toHaveTextContent("Can't play this file")
    expect(screen.getByTestId("audio-play")).toBeDisabled()
  })
})
