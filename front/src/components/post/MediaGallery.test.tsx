import { fireEvent, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"
import { makePostMedia, makeVideoMedia } from "@/test/factories/posts"
import { renderWith } from "@/test/render/providers"
import { MediaGallery } from "./MediaGallery"

// Media lay out as the post's network shows them — one item at
// its shape, 2–4 a mosaic, more a "+N" tile; editing past the grid is a strip
// (nothing hidden), and a strip network (Threads) always is.
const media = (n: number) => Array.from({ length: n }, (_, i) => makePostMedia({ id: `m${i}`, position: i }))

describe("MediaGallery", () => {
  it("lays two to four out as one grid, every item in it", () => {
    renderWith(<MediaGallery media={media(3)} />)
    expect(screen.getByTestId("media-gallery")).toHaveAttribute("data-layout", "grid")
    expect(screen.getAllByTestId("media-item")).toHaveLength(3)
    expect(screen.queryByTestId("media-more")).toBeNull()
  })

  it("counts what the grid does not show on its last tile, read only", () => {
    renderWith(<MediaGallery media={media(6)} />)
    expect(screen.getAllByTestId("media-item")).toHaveLength(4)
    expect(screen.getByTestId("media-more")).toHaveTextContent(/^\+2$/)
  })

  it("an edited gallery past the grid is a strip: every item, nothing behind +N", () => {
    renderWith(<MediaGallery media={media(6)} isEditable onDelete={() => {}} />)
    expect(screen.getByTestId("media-gallery")).toHaveAttribute("data-layout", "strip")
    expect(screen.getAllByTestId("media-item")).toHaveLength(6)
    expect(screen.queryByTestId("media-more")).toBeNull()
    expect(screen.getAllByRole("button", { name: "Remove media" })).toHaveLength(6)
  })

  it("takes the network's layout: Threads a strip, several networks X's", () => {
    const { unmount } = renderWith(<MediaGallery media={media(3)} platform="threads" />)
    expect(screen.getByTestId("media-gallery")).toHaveAttribute("data-layout", "strip")
    expect(screen.getByTestId("media-gallery")).toHaveAttribute("data-preset", "threads")
    unmount()
    renderWith(<MediaGallery media={media(3)} platform={null} />)
    expect(screen.getByTestId("media-gallery")).toHaveAttribute("data-preset", "x")
  })

  it("plays a post's one video in place; a video tile opens it in the preview", () => {
    const clip = makeVideoMedia(1000, { id: "v", durationSeconds: 8, width: 1080, height: 1920 })
    const play = vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined)
    const { unmount } = renderWith(<MediaGallery media={[clip]} />)
    // The feed's look: its first frame under a play mark, no browser control bar until it plays.
    expect(screen.getByTestId("media-video")).not.toHaveAttribute("controls")
    expect(screen.getByTestId("media-duration")).toHaveTextContent(/^0:08$/)
    expect(screen.queryByRole("button", { name: /Open preview/ })).toBeNull()
    fireEvent.click(screen.getByRole("button", { name: /^Play / }))
    expect(play).toHaveBeenCalledTimes(1)
    expect(screen.getByTestId("media-video")).not.toHaveAttribute("controls")
    fireEvent.play(screen.getByTestId("media-video"))
    expect(screen.getByTestId("media-video")).toHaveAttribute("controls")
    expect(screen.getByRole("button", { name: "Pause video" })).toBeInTheDocument()
    expect(screen.queryByTestId("media-play")).toBeNull()
    play.mockRestore()
    unmount()
    renderWith(<MediaGallery media={[makePostMedia({ id: "p" }), clip]} />)
    expect(screen.getByTestId("media-duration")).toHaveTextContent(/^0:08$/)
    fireEvent.click(screen.getAllByRole("button", { name: /Open preview/ })[1])
    expect(screen.getByTestId("media-viewer-video")).toHaveAttribute("controls")
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "ArrowRight" })
    expect(screen.getByRole("dialog").querySelector("img")).toBeInTheDocument()
  })

  it("opens the preview on a plain click when the strip has nothing to scroll", () => {
    renderWith(<MediaGallery media={media(3)} />)
    const second = screen.getAllByTestId("media-image")[1]
    fireEvent.pointerDown(second, { button: 0, pointerType: "mouse", pointerId: 1 })
    fireEvent.pointerUp(second, { button: 0, pointerType: "mouse", pointerId: 1 })
    fireEvent.click(second)
    expect(screen.getByRole("dialog")).toBeInTheDocument()
  })

  it("names an image by its alt text, else neutrally — never by its file name", () => {
    renderWith(<MediaGallery media={[
      makePostMedia({ id: "a", position: 0, fileName: "chat-photo-1-0123456789ab.jpg" }),
      makePostMedia({ id: "b", position: 1, fileName: "IMG_0001.jpg", altText: "A red cup on a desk" }),
    ]} />)
    const [plain, described] = screen.getAllByTestId("media-image")
    expect(plain).toHaveAttribute("alt", "Attached image")
    expect(described).toHaveAttribute("alt", "A red cup on a desk")
    fireEvent.click(plain)
    expect(screen.getByRole("dialog").querySelector("img")).toHaveAttribute("alt", "Attached image")
  })

  it("says Preparing on an upload tile until its first byte goes, then its percent", () => {
    const file = new File(["x"], "clip.mp4", { type: "video/mp4" })
    const { rerender } = renderWith(<MediaGallery media={[]} uploads={[{ id: "u1", file, progress: 0, status: "uploading", isVideo: true }]} />)
    expect(screen.getByTestId("media-upload")).toHaveTextContent("Preparing…")
    rerender(<MediaGallery media={[]} uploads={[{ id: "u1", file, progress: 12, status: "uploading", isVideo: true }]} />)
    expect(screen.getByTestId("media-upload")).toHaveTextContent("12%")
    expect(screen.getByTestId("media-upload")).not.toHaveTextContent("Preparing…")
  })

  it("a re-uploaded file takes its expired tile's slot, not the end", () => {
    const expired = makePostMedia({ id: "old", position: 1, status: "removed" })
    const onReorder = vi.fn()
    const props = { isEditable: true, onDelete: () => {}, onReorder, onReupload: () => {} }
    const { rerender } = renderWith(<MediaGallery media={[makePostMedia({ id: "a" }), expired, makePostMedia({ id: "c" })]} {...props} />)
    fireEvent.click(screen.getByRole("button", { name: "Re-upload" }))
    const file = new File(["x"], "new.jpg", { type: "image/jpeg" })
    // The expired row goes, the new file uploads, then lands last as the server numbers it.
    rerender(<MediaGallery media={[makePostMedia({ id: "a" }), makePostMedia({ id: "c" })]} uploads={[{ id: "u", file, progress: 50, status: "uploading", isVideo: false }]} {...props} />)
    expect(onReorder).not.toHaveBeenCalled()
    rerender(<MediaGallery media={[makePostMedia({ id: "a" }), makePostMedia({ id: "c" }), makePostMedia({ id: "new" })]} {...props} />)
    expect(onReorder).toHaveBeenCalledExactlyOnceWith(["a", "new", "c"])
  })

  it("a short expired tile keeps every way out as an icon with its label", () => {
    const expired = makePostMedia({ id: "old", status: "removed" })
    renderWith(<MediaGallery media={[makePostMedia({ id: "a" }), expired]} isEditable onDelete={() => {}} onReupload={() => {}} />)
    expect(screen.getByRole("button", { name: "Re-upload" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Remove" })).toBeInTheDocument()
    expect(screen.getByText("Expired")).toBeInTheDocument()
  })

  // A file the server refused for good (413/422, or the size
  // check before upload) fails again on every try — its tile offers Remove only.
  it("a failed upload offers Retry unless it was a final refusal", () => {
    const file = new File(["x"], "photo.png", { type: "image/png" })
    const failed = (id: string, retryable?: boolean) =>
      ({ id, file, progress: 0, status: "error" as const, error: "photo.png: Uploaded file is empty", retryable })
    const { unmount } = renderWith(
      <MediaGallery media={[]} uploads={[failed("u1")]} isEditable onRetry={() => {}} onCancel={() => {}} />,
    )
    expect(screen.getByRole("button", { name: "Retry upload" })).toBeInTheDocument()
    unmount()
    renderWith(
      <MediaGallery media={[]} uploads={[failed("u2", false)]} isEditable onRetry={() => {}} onCancel={() => {}} />,
    )
    expect(screen.queryByRole("button", { name: "Retry upload" })).toBeNull()
    expect(screen.getByRole("button", { name: "Cancel upload" })).toBeInTheDocument()
  })
})

it("keeps a post's video cover on the editable gallery (a YouTube card being edited)", () => {
  renderWith(<MediaGallery media={[makeVideoMedia(1000)]} isEditable onDelete={() => {}} videoPoster="https://cdn.test/cover.png" />)
  expect(screen.getByTestId("media-video")).toHaveAttribute("poster", "https://cdn.test/cover.png")
})
