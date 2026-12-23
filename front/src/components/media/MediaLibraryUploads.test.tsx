import { beforeEach, describe, expect, it, vi } from "vitest"
import { http, HttpResponse } from "msw"

import { ApiError } from "@/services/api"
import type { MediaAsset, MediaLibraryPage } from "@/services/mediaLibrary"
import { api } from "@/test/msw/base"
import { captureRequests } from "@/test/msw/record"
import { server } from "@/test/msw/server"
import { screen, userEvent, waitFor, within } from "@/test/render"
import { renderWith } from "@/test/render/providers"

const upload = vi.hoisted(() => ({ fn: vi.fn(), held: vi.fn((_error: unknown): string | undefined => undefined) }))
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
import { toast } from "sonner"
vi.mock("@/services/mediaLibrary", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/mediaLibrary")>()),
  uploadLibraryFile: upload.fn,
  heldReservation: upload.held,
}))

import { ImageProcessingError } from "@/lib/imageProcessing"
import { LibraryImageTooLarge } from "@/services/mediaLibrary"
import { MediaLibraryDialog } from "./MediaLibraryDialog"

function asset(id: string, file_name: string): MediaAsset {
  return {
    id, url: `https://cdn.test/u/library/${id}.jpg`, media_type: "image", mime_type: "image/jpeg", file_size: 2048,
    file_name, alt_text: null, created_at: "2026-11-17T10:00:00Z", used_in_posts: 0,
  }
}

function page(items: MediaAsset[], usage: Partial<MediaLibraryPage["usage"]> = {}): MediaLibraryPage {
  return { items, total: items.length, usage: { files: items.length, bytes: 4096, max_bytes: 200 * 1024 * 1024, over_limit: false, ...usage } }
}

function file(name: string, type = "image/jpeg") {
  return new File(["x"], name, { type })
}

let stored: MediaAsset[] = []

beforeEach(() => {
  stored = []
  upload.fn.mockReset()
  upload.held.mockReset()
  server.use(http.get(api("/api/media-library"), () => HttpResponse.json(page(stored))))
})

describe("MediaLibraryDialog uploads", () => {
  it("says Preparing while the file is read, and Clear on a failed resumable upload gives its space back and re-reads the meter", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined)
    const failure = new ApiError(500, "boom")
    let hashed: () => void = () => undefined
    upload.fn.mockImplementation(async (_f: File, onProgress?: (p: number) => void) => {
      await new Promise<void>((resolve) => { hashed = resolve })
      onProgress?.(10)
      throw failure
    })
    upload.held.mockImplementation((error) => (error === failure ? "res-1" : undefined))
    const requests = captureRequests()
    let released = false
    server.use(
      http.delete(api("/api/media-library/res-1"), () => { released = true; return new HttpResponse(null, { status: 204 }) }),
      http.get(api("/api/media-library"), () => HttpResponse.json(page([], { bytes: released ? 1024 * 1024 : 50 * 1024 * 1024 }))),
    )
    const user = userEvent.setup({ applyAccept: false })
    renderWith(<MediaLibraryDialog open postId="p1" onAttached={vi.fn()} />, { auth: true })

    await user.upload(await screen.findByTestId("library-file-input"), [file("clip.mp4", "video/mp4")])
    const queue = await screen.findByTestId("library-upload-queue")
    expect(await within(queue).findByText("Preparing…")).toBeInTheDocument()
    hashed()
    expect(await within(queue).findByRole("button", { name: "Try again" })).toBeInTheDocument()
    await user.click(within(queue).getByRole("button", { name: "Clear" }))
    await waitFor(async () => expect((await requests.matching("/media-library/res-1")).map((r) => [r.method, r.searchParams]))
      .toEqual([["DELETE", { pending_only: "true" }]]))
    // The meter reads the freed space at once, not on the next refetch.
    expect(await within(await screen.findByTestId("library-usage")).findByText(/^1 MB/)).toBeInTheDocument()
  })

  it("offers no Try again on a refusal the same file meets again, only Remove, and logs no error for it", async () => {
    const logged = vi.spyOn(console, "error").mockImplementation(() => undefined)
    const boom = new ApiError(500, "boom")
    upload.fn.mockImplementation(async (f: File) => {
      if (f.name === "damaged.gif") throw new ApiError(422, "This image file is damaged or not a real image. Try exporting it again.")
      if (f.name === "huge.png") throw new ApiError(413, "File too large. Max 8MB for images")
      if (f.name === "broken.jpg") throw new ImageProcessingError("image_unreadable", "broken.jpg can't be decoded as an image")
      throw boom
    })
    const user = userEvent.setup({ applyAccept: false })
    renderWith(<MediaLibraryDialog open postId="p1" onAttached={vi.fn()} />, { auth: true })

    await user.upload(await screen.findByTestId("library-file-input"), [
      file("damaged.gif", "image/gif"), file("huge.png", "image/png"), file("broken.jpg"), file("flaky.jpg"),
      new File([], "empty.mp4", { type: "video/mp4" }),
    ])
    const queue = await screen.findByTestId("library-upload-queue")
    await waitFor(() => expect(within(queue).getAllByRole("listitem").map((row) => row.getAttribute("data-status"))).toEqual(["failed", "failed", "failed", "failed", "failed"]))
    expect(within(queue).getAllByRole("button", { name: "Try again" })).toHaveLength(1)
    expect(within(queue).queryByRole("button", { name: "Remove flaky.jpg" })).not.toBeInTheDocument()
    expect(within(queue).getByRole("button", { name: "Remove broken.jpg" })).toBeInTheDocument()
    // An empty file never uploads: the server's own words, Remove only.
    expect(within(queue).getByText("Uploaded file is empty")).toBeInTheDocument()
    expect(within(queue).getByRole("button", { name: "Remove empty.mp4" })).toBeInTheDocument()
    expect(upload.fn.mock.calls.map(([f]) => (f as File).name)).not.toContain("empty.mp4")
    // Only the 500 is a defect worth an error report.
    expect(logged.mock.calls).toEqual([["Library upload failed", boom]])
    await user.click(within(queue).getByRole("button", { name: "Remove damaged.gif" }))
    expect(within(queue).queryByText("damaged.gif")).not.toBeInTheDocument()
    expect(within(queue).getByRole("button", { name: "Remove huge.png" })).toBeInTheDocument()
  })

  it("uploads from the composer's picker too, each file on its own: a failure never stops the rest, a queued file can be cancelled", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined)
    let releaseFirst: () => void = () => undefined
    upload.fn.mockImplementation(async (f: File, onProgress?: (p: number) => void) => {
      if (f.name === "one.jpg") {
        onProgress?.(40)
        await new Promise<void>((resolve) => { releaseFirst = resolve })
      }
      if (f.name === "two.jpg") throw new ApiError(500, "boom")
      if (f.name === "big.jpg") throw new LibraryImageTooLarge("big.jpg")
      const made = asset(`id-${f.name}`, f.name)
      stored = [made, ...stored]
      return made
    })
    const user = userEvent.setup({ applyAccept: false })
    renderWith(<MediaLibraryDialog open postId="p1" onAttached={vi.fn()} />, { auth: true })

    const input = await screen.findByTestId("library-file-input")
    await user.upload(input, [
      file("one.jpg"), file("two.jpg"), file("notes.pdf", "application/pdf"), file("big.jpg"), file("three.jpg"), file("four.jpg"),
    ])

    const queue = await screen.findByTestId("library-upload-queue")
    expect(await within(queue).findByText("Uploading… 40%")).toBeInTheDocument()
    expect(within(queue).getByText("Unsupported file type: notes.pdf")).toBeInTheDocument()
    await user.click(within(queue).getByRole("button", { name: "Cancel four.jpg" }))
    releaseFirst()

    await waitFor(() => expect(upload.fn).toHaveBeenCalledTimes(4))
    expect(upload.fn.mock.calls.map(([f]) => (f as File).name)).toEqual(["one.jpg", "two.jpg", "big.jpg", "three.jpg"])
    expect(await within(queue).findByText("big.jpg is over 8 MB even after compression")).toBeInTheDocument()
    expect(within(queue).getByText("Cancelled")).toBeInTheDocument()
    const rows = within(queue).getAllByRole("listitem")
    expect(rows.map((row) => row.getAttribute("data-status"))).toEqual(["failed", "failed", "failed", "done", "done", "cancelled"])
    expect(within(queue).getByRole("status")).toHaveTextContent("2 uploaded, 3 failed, 1 cancelled")

    // In the picker the new files are picked for the post, in upload order.
    await waitFor(() => expect(screen.getByRole("button", { name: /^three\.jpg/ })).toHaveAttribute("aria-pressed", "true"))
    expect(screen.getByRole("button", { name: /^one\.jpg/ })).toHaveAttribute("aria-pressed", "true")
    expect(screen.getByText("2 of 4 picked")).toBeInTheDocument()

    await user.click(within(queue).getByRole("button", { name: "Clear" }))
    expect(screen.queryByTestId("library-upload-queue")).not.toBeInTheDocument()
  })

  it("an upload past the pick's room stays in the library unpicked, and says so", async () => {
    upload.fn.mockImplementation(async (f: File) => {
      const made = asset(`id-${f.name}`, f.name)
      stored = [made, ...stored]
      return made
    })
    const user = userEvent.setup({ applyAccept: false })
    renderWith(<MediaLibraryDialog open postId="p1" maxSelect={2} onAttached={vi.fn()} />, { auth: true })

    await user.upload(await screen.findByTestId("library-file-input"), [file("one.jpg"), file("two.jpg"), file("three.jpg")])

    await waitFor(() => expect(toast.info).toHaveBeenCalledWith(
      "1 uploaded file wasn't picked: this post has no room for more. They stay in your library.",
    ))
    expect(screen.getByText("2 of 2 picked")).toBeInTheDocument()
    expect(await screen.findByRole("button", { name: /^three\.jpg/ })).toHaveAttribute("aria-pressed", "false")
  })



  it("shows only what is stored, with no bar, for a user with no limit", async () => {
    server.use(http.get(api("/api/media-library"), () => HttpResponse.json(page([asset("a1", "beach.jpg")], { max_bytes: null }))))
    renderWith(<MediaLibraryDialog open postId="p1" />, { auth: true })

    const usage = await screen.findByTestId("library-usage")
    expect(usage).toHaveTextContent(/^Media library space4 KB$/)
    expect(within(usage).queryByRole("progressbar")).not.toBeInTheDocument()
  })
})
