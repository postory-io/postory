/** A skill's own cover in its form: upload, Media, replace, remove, refusals, retry. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { ApiError } from "@/services/api"
import type { MediaAsset } from "@/services/mediaLibrary"
import { fireEvent, renderWithProviders, screen, userEvent, waitFor, within } from "@/test/render"
import type { Skill } from "@/types/skill"

const upload = vi.hoisted(() => vi.fn())
vi.mock("@/services/mediaLibrary", async (original) => ({
  ...(await original<typeof import("@/services/mediaLibrary")>()),
  uploadLibraryFile: upload,
}))
// Media itself has its own tests: here it only hands back what was picked.
vi.mock("@/components/media/MediaLibraryDialog", () => ({
  MediaLibraryDialog: ({ onPicked, onOpenChange, maxSelect, refusePick }: {
    onPicked: (assets: unknown[]) => void
    onOpenChange: (open: boolean) => void
    maxSelect: number
    refusePick: (picked: unknown[], next: { media_type: string }) => string | null
  }) => (
    <div data-testid="media-dialog" data-max={maxSelect}>
      <span>{refusePick([], { media_type: "video" })}</span>
      <span data-testid="image-pick">{refusePick([], { media_type: "image" }) ?? "ok"}</span>
      <button type="button" onClick={() => { onPicked([{ id: "lib-1", url: "https://cdn.test/lib.png" }]); onOpenChange(false) }}>pick</button>
    </div>
  ),
}))

import { LibraryImageTooLarge } from "@/services/mediaLibrary"

import { SkillForm } from "./SkillForm"

const asset = (id: string) => ({ id, url: `https://cdn.test/${id}.png`, media_type: "image" }) as MediaAsset
const png = (name = "cover.png") => new File(["x"], name, { type: "image/png" })
const mine: Skill = {
  id: "s1", name: "Mine", slug: "mine", description: "when", instructions: "do", kind: "general", autoApply: true, always: false,
  isDefault: false, enabled: true, coverAssetId: "old", coverUrl: "https://cdn.test/old.png", order: 0, lastUsedAt: null,
  createdAt: "2026-11-30T00:00:00Z", updatedAt: "2026-11-30T00:00:00Z",
}

function mount(skill: Skill | null = null) {
  const onSubmit = vi.fn().mockResolvedValue(undefined)
  renderWithProviders(<SkillForm open onOpenChange={vi.fn()} skill={skill} onSubmit={onSubmit} />)
  return onSubmit
}
const field = () => screen.getByTestId("skill-cover-field")
const shown = () => within(field()).getByTestId("skill-cover").querySelector("img")?.getAttribute("src") ?? null
const choose = (file: File) => fireEvent.change(screen.getByTestId("skill-cover-input"), { target: { files: [file] } })
const save = () => userEvent.click(screen.getByTestId("skill-save"))
async function fill() {
  await userEvent.type(screen.getByTestId("skill-name"), "New one")
  await userEvent.type(screen.getByTestId("skill-instructions"), "do")
}

beforeEach(() => { upload.mockReset() })
afterEach(() => { vi.restoreAllMocks() })

describe("SkillCoverField", () => {
  it("uploads a picture for a new skill, saving only once the upload is in", async () => {
    let land!: (a: MediaAsset) => void
    upload.mockImplementation((_file, onProgress: (n: number) => void) => {
      onProgress(40)
      return new Promise((resolve) => { land = resolve })
    })
    const onSubmit = mount()
    await fill()
    choose(png())
    expect(await within(field()).findByRole("progressbar")).toHaveAttribute("aria-valuenow", "40")
    expect(screen.getByTestId("skill-save")).toBeDisabled()
    fireEvent.submit(screen.getByTestId("skill-save").closest("form")!)
    expect(onSubmit).not.toHaveBeenCalled()
    land(asset("new"))
    await waitFor(() => expect(shown()).toBe("https://cdn.test/new.png"))
    await save()
    expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({ name: "New one", coverAssetId: "new" }))
  })

  it("takes one image from Media, by keyboard", async () => {
    const onSubmit = mount(mine)
    const pick = screen.getByRole("button", { name: "Replace cover" })
    pick.focus()
    await userEvent.keyboard("{Enter}")
    await userEvent.click(await screen.findByTestId("skill-cover-library"))
    expect(screen.getByTestId("media-dialog")).toHaveAttribute("data-max", "1")
    expect(screen.getByText("Only images can be added")).toBeInTheDocument()
    expect(screen.getByTestId("image-pick")).toHaveTextContent("ok")
    await userEvent.click(screen.getByText("pick"))
    expect(shown()).toBe("https://cdn.test/lib.png")
    await save()
    expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({ coverAssetId: "lib-1" }))
  })

  it("removes a cover, sent as an empty id, and leaves an untouched one out", async () => {
    const onSubmit = mount(mine)
    expect(shown()).toBe("https://cdn.test/old.png")
    await save()
    expect(onSubmit.mock.calls[0][0]).not.toHaveProperty("coverAssetId")
    await userEvent.click(screen.getByRole("button", { name: "Remove cover" }))
    expect(shown()).toBeNull()
    expect(screen.getByRole("button", { name: "Add cover" })).toBeInTheDocument()
    await waitFor(() => expect(screen.getByTestId("skill-cover-pick")).toHaveFocus())
    await save()
    expect(onSubmit.mock.calls[1][0]).toMatchObject({ coverAssetId: "" })
  })

  it("gives a default its art back", async () => {
    const onSubmit = mount({ ...mine, slug: "viral-post", isDefault: true })
    await userEvent.click(screen.getByRole("button", { name: "Remove cover" }))
    expect(decodeURIComponent(shown() ?? "")).toContain("/images/skills/viral-post.webp")
    await save()
    expect(onSubmit.mock.calls[0][0]).toMatchObject({ coverAssetId: "" })
  })

  it("refuses a file that is no image, uploading nothing and keeping the cover", () => {
    mount(mine)
    choose(new File(["x"], "clip.mp4", { type: "video/mp4" }))
    expect(screen.getByTestId("skill-cover-error")).toHaveTextContent("Only JPEG, PNG, WebP and GIF images can be added")
    expect(upload).not.toHaveBeenCalled()
    expect(shown()).toBe("https://cdn.test/old.png")
  })

  it("says why a too large image failed, with no retry", async () => {
    upload.mockRejectedValue(new LibraryImageTooLarge("big.png"))
    mount()
    choose(png("big.png"))
    const error = await screen.findByTestId("skill-cover-error")
    expect(error).toHaveTextContent("big.png is over 8 MB even after compression")
    expect(within(error).queryByRole("button", { name: "Retry" })).toBeNull()
    await userEvent.click(within(error).getByRole("button", { name: "Dismiss" }))
    expect(screen.queryByTestId("skill-cover-error")).toBeNull()
  })

  it("retries a failed upload", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined)
    upload.mockRejectedValueOnce(new TypeError("Failed to fetch")).mockResolvedValueOnce(asset("again"))
    mount()
    choose(png())
    const error = await screen.findByTestId("skill-cover-error")
    await userEvent.click(within(error).getByRole("button", { name: "Retry" }))
    await waitFor(() => expect(shown()).toBe("https://cdn.test/again.png"))
    expect(screen.queryByTestId("skill-cover-error")).toBeNull()
  })

  it("says a server fault in plain words", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined)
    upload.mockRejectedValue(new ApiError(500, "Internal server error", { endpoint: "/api/media-library/upload", method: "POST" }))
    mount()
    choose(png())
    const error = await screen.findByTestId("skill-cover-error")
    expect(error).toHaveTextContent("Couldn't upload that file")
    expect(error).not.toHaveTextContent("Internal server error")
    expect(within(error).getByRole("button", { name: "Retry" })).toBeInTheDocument()
  })

  it("cancels an upload in flight, keeping the cover it had", async () => {
    upload.mockImplementation((_f, _p, _d, signal: AbortSignal) => new Promise((_, reject) => {
      signal.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")))
    }))
    const onSubmit = mount(mine)
    choose(png())
    await userEvent.click(await screen.findByRole("button", { name: "Cancel upload of cover.png" }))
    expect(shown()).toBe("https://cdn.test/old.png")
    await waitFor(() => expect(screen.getByTestId("skill-save")).toBeEnabled())
    await save()
    expect(onSubmit.mock.calls[0][0]).not.toHaveProperty("coverAssetId")
  })

  it("says on the field that the picked file is gone", async () => {
    const onSubmit = mount(mine)
    onSubmit.mockRejectedValue(new ApiError(422, "That image is not in your media library", {
      endpoint: "/api/skills", method: "PUT", body: { detail: "That image is not in your media library", code: "skill_cover_unavailable" },
    }))
    await save()
    expect(await screen.findByTestId("skill-cover-error")).toHaveTextContent("This image is no longer in Media. Pick another one.")
  })
})
