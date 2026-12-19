import { expect, it, vi } from "vitest"
import { fireEvent, renderWithProviders, screen } from "@/test/render"
import userEvent from "@testing-library/user-event"
import { MediaViewerDialog, ViewerMenuItem } from "./MediaViewer"

const items = [
  { key: "v", url: "/demo.mp4", video: true, alt: "Clip", width: 1080, height: 1920 },
  { key: "p", url: "/photo.jpg", alt: "Photo" },
]

it("lets native video controls and the central toggle own seeking arrows, with gallery arrows still available", () => {
  const change = vi.fn()
  const { baseElement } = renderWithProviders(
    <MediaViewerDialog open onOpenChange={() => undefined} title="Clip" description="A clip" index={0} onIndexChange={change} items={items} />,
  )
  fireEvent.keyDown(screen.getByRole("button", { name: "Play video" }), { key: "ArrowRight" })
  fireEvent.keyDown(baseElement.querySelector("video")!, { key: "ArrowLeft" })
  expect(change).not.toHaveBeenCalled()
  fireEvent.keyDown(window, { key: "ArrowRight" })
  expect(change).toHaveBeenCalledWith(1)
  fireEvent.click(screen.getByRole("button", { name: "Next" }))
  expect(change).toHaveBeenCalledTimes(2)
  expect(screen.getByTestId("media-viewer-position")).toHaveTextContent("1 / 2")
})

it("fits the file to the stage in its own shape and closes on a click around it, never on it", () => {
  const close = vi.fn()
  renderWithProviders(
    <MediaViewerDialog open onOpenChange={close} title="Clip" description="A clip" index={0} items={[items[0]]} />,
  )
  const player = screen.getByTestId("media-viewer-video").closest("[data-video-player]") as HTMLElement
  expect(player.style.aspectRatio).toContain(String(1080 / 1920))
  expect(player.style.width).toMatch(/^min\(100cqw, [0-9.]+cqh\)$/)
  fireEvent.click(screen.getByTestId("media-viewer-video"))
  expect(close).not.toHaveBeenCalled()
  fireEvent.click(screen.getByTestId("media-viewer-stage").querySelector("[data-viewer-backdrop]")!)
  expect(close).toHaveBeenCalledWith(false)
})

it("shows the panel only when there is something to say or do, one main button and the rest in ⋯", async () => {
  const { unmount } = renderWithProviders(
    <MediaViewerDialog open onOpenChange={() => undefined} title="Photo" description="A photo" index={0} items={[items[1]]} />,
  )
  expect(screen.getByTestId("media-viewer")).toHaveAttribute("data-layout", "stage")
  expect(screen.queryByTestId("media-viewer-details")).toBeNull()
  unmount()
  const other = vi.fn()
  const user = userEvent.setup()
  renderWithProviders(
    <MediaViewerDialog open onOpenChange={() => undefined} title="Photo" description="A photo" index={0} items={[items[1]]}
      details={<p>Facts</p>} primary={<button type="button">Act</button>}
      more={<ViewerMenuItem testId="other" icon={null} label="Other" note="Waits" onSelect={other} />} />,
  )
  expect(screen.getByTestId("media-viewer")).toHaveAttribute("data-layout", "panel")
  // One main button; every other action in the ⋯ beside it.
  expect(screen.getByTestId("media-viewer-actions")).toHaveTextContent("Act")
  expect(screen.queryByTestId("other")).toBeNull()
  await user.click(screen.getByRole("button", { name: "More actions" }))
  await user.click(await screen.findByRole("menuitem", { name: /Other/ }))
  expect(other).toHaveBeenCalled()
})
