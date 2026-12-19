import { expect, it, vi } from "vitest"
import { fireEvent, renderWithProviders, screen } from "@/test/render"
import { TikTokMedia } from "./TikTokMedia"

it("keeps the cover chooser attached to the actual video ref and current frame", () => {
  const cover = vi.fn()
  const { container } = renderWithProviders(<TikTokMedia files={[{ id: "v", url: "/clip.mp4", type: "video", name: "Clip", duration: 30 }]}
    cover={0} frameChooser onCover={cover} onMove={vi.fn()} />)
  const video = container.querySelector("video")!
  expect(video.closest("[data-video-player]")).not.toBeNull()
  fireEvent.change(screen.getByRole("spinbutton"), { target: { value: "5.2" } })
  expect(cover).toHaveBeenLastCalledWith(5.2)
  expect(video.currentTime).toBe(5.2)
  video.currentTime = 8.5
  fireEvent.click(screen.getByRole("button", { name: "Use current frame" }))
  expect(cover).toHaveBeenLastCalledWith(8.5)
})
