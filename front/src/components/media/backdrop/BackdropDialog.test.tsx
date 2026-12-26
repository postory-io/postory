import { useState } from "react"
import { http, HttpResponse } from "msw"
import { beforeEach, describe, expect, it, vi } from "vitest"

import analytics from "@/lib/analytics"
import { api } from "@/test/msw/base"
import { captureRequests } from "@/test/msw/record"
import { server } from "@/test/msw/server"
import { ApiError } from "@/services/api"
import { BACKDROP_PRESETS } from "@/services/backdrops"
import { act, fireEvent, renderWithProviders, screen, userEvent, waitFor, within } from "@/test/render"

import { BackdropDialog, type BackdropDialogProps } from "./BackdropDialog"

vi.mock("@/lib/analytics", () => ({ default: { capture: vi.fn() } }))
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ user: { id: "u1" } }) }))
const elements = vi.hoisted(() => ({ value: { items: [] as unknown[], isLoading: false, loaded: true, failed: false, refresh: vi.fn(), create: vi.fn() } }))
vi.mock("@/hooks/useElements", () => ({ useElements: () => elements.value }))
const uploaded = vi.hoisted(() => ({ value: (() => undefined) as (asset: object) => void }))
vi.mock("@/components/media/useLibraryUploads", () => ({
  useLibraryUploads: ({ onUploaded }: { onUploaded: (asset: object) => void }) => {
    uploaded.value = onUploaded
    return { items: [], busy: false, add: vi.fn(), retry: vi.fn(), remove: vi.fn(), cancel: vi.fn(), cancelQueued: vi.fn(), clearFinished: vi.fn() }
  },
}))
vi.mock("@/hooks/useAccessState", () => ({ useAccessState: () => ({ planFirst: () => false }) }))

const PHOTO = { id: "photo", url: "https://cdn.test/photo.png", width: 1200, height: 800 }
const TARGET = { imageId: "photo", url: PHOTO.url, width: 1200, height: 800 }
const RESULT = { id: "made", url: "https://cdn.test/made.jpg", media_type: "image", mime_type: "image/jpeg", file_size: 1, file_name: "made.jpg", created_at: "2026-12-22T00:00:00Z", used_in_posts: 0, backdrop: null }

const file = (assetId: string, extra: object = {}) =>
  ({ assetId, url: `https://cdn.test/${assetId}.jpg`, width: 1600, height: 900, altText: null, available: true, mediaType: "image", ...extra })
const element = (name: string, category: string, images: object[]) => ({ id: name, name, slug: name.toLowerCase(), text: "", category, images })

const MODELS = {
  models: [{ id: "banana", label: "Banana", price_credits: 14, price_credits_with_photos: 14, max_references: 3, match_aspects: [], resolutions: [], default_resolution: null }],
  default_model: "banana", aspects: ["1:1", "16:9"], match_aspects: [], prompt_max: 2000,
}

function serve(state: object = { original: PHOTO, backdrop: null }) {
  server.use(
    http.get(api("/api/media-library/backdrop/:id"), () => HttpResponse.json(state)),
    http.post(api("/api/media-library/backdrop"), () => HttpResponse.json(RESULT)),
  )
}

const refuse = (code: string, status = 422) => server.use(
  http.post(api("/api/media-library/backdrop"), () => HttpResponse.json({ detail: "Refused", code }, { status })),
)

function open(props: Partial<BackdropDialogProps> = {}) {
  const onDone = vi.fn()
  const onClose = vi.fn()
  function Host() {
    const [target, setTarget] = useState<BackdropDialogProps["target"]>(TARGET)
    return (
      <>
        <button type="button" onClick={() => setTarget(TARGET)}>Again</button>
        <BackdropDialog target={target} source="media" onDone={onDone} onClose={() => { onClose(); setTarget(null) }} {...props} />
      </>
    )
  }
  return { onDone, onClose, ...renderWithProviders(<Host />) }
}

const apply = () => screen.getByTestId("backdrop-apply")
/** The tiles of the user's own backgrounds, over the ready-made ones. */
const own = () => within(screen.getByRole("group", { name: "Backgrounds" })).getAllByTestId("backdrop-tile")
const opened = () => waitFor(() => expect(analytics.capture).toHaveBeenCalledWith("backdrop_opened", expect.anything()))

beforeEach(() => {
  vi.mocked(analytics.capture).mockClear()
  window.localStorage.clear()
  elements.value = { items: [], isLoading: false, loaded: true, failed: false, refresh: vi.fn(), create: vi.fn() }
  server.use(
    http.get(api("/api/media-library"), () => HttpResponse.json({ items: [], total: 0, usage: null })),
    http.get(api("/api/media-library/folders"), () => HttpResponse.json([])),
    http.get(api("/api/images/models"), () => HttpResponse.json({ ...MODELS, models: [] })),
  )
})

describe("BackdropDialog", () => {
  it("opens on Elements, Brand, each image of an element its own tile", async () => {
    elements.value.items = [
      element("Kit", "brand", [file("bg1"), file("bg2"), file("gone", { available: false, url: null }), file("clip", { mediaType: "video" })]),
      element("Mia", "character", [file("mia")]),
    ]
    serve()
    open()
    expect(await screen.findByRole("radio", { name: "Elements" })).toBeChecked()
    expect(screen.getByRole("radio", { name: "Brand" })).toBeChecked()
    expect(own()).toHaveLength(2)
    expect(screen.getAllByTestId("backdrop-tile")).toHaveLength(2 + BACKDROP_PRESETS.length)
    await opened()
    expect(apply()).toBeDisabled()
    expect(screen.getByTestId("backdrop-hint")).toBeInTheDocument()
  })

  it("sends the chosen element image with the settings, then hands the new file over and closes", async () => {
    elements.value.items = [element("Kit", "brand", [file("bg1"), file("bg2")])]
    serve()
    const requests = captureRequests()
    const { onDone, onClose } = open()
    const user = userEvent.setup()
    await opened()
    await user.click(own()[1])
    expect(screen.getByTestId("backdrop-preview-background")).toHaveAttribute("src", "https://cdn.test/bg2.jpg")
    fireEvent.change(screen.getByRole("slider", { name: "Margins" }), { target: { value: "12" } })
    fireEvent.change(screen.getByRole("slider", { name: "Corners" }), { target: { value: "20" } })
    await user.click(screen.getByRole("radio", { name: "16:9" }))
    await user.click(screen.getByRole("radio", { name: "Strong" }))
    await user.click(apply())
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    const sent = (await requests.matching("/api/media-library/backdrop")).find((request) => request.method === "POST")
    expect(sent?.jsonBody).toEqual({ image_id: "photo", background: "bg2", shape: "16:9", padding: 12, corners: 20, shadow: "strong" })
    expect(onDone).toHaveBeenCalledWith(expect.objectContaining({ id: "made" }))
    expect(analytics.capture).toHaveBeenCalledWith("backdrop_applied",
      { source: "media", background: "element", shape: "16:9", padding: 12, corners: 20, shadow: "strong" })
  })

  it("remembers the last background and settings", async () => {
    serve()
    open()
    const user = userEvent.setup()
    await opened()
    await user.click(screen.getByRole("button", { name: "Ocean" }))
    fireEvent.change(screen.getByRole("slider", { name: "Margins" }), { target: { value: "15" } })
    await user.click(apply())
    await waitFor(() => expect(screen.queryByTestId("backdrop-dialog")).not.toBeInTheDocument())
    await user.click(screen.getByRole("button", { name: "Again" }))
    await waitFor(() => expect(apply()).toBeEnabled())
    expect(screen.getByRole("slider", { name: "Margins" })).toHaveValue("15")
    expect(screen.getByRole("button", { name: "Ocean" })).toHaveAttribute("aria-pressed", "true")
  })

  it("opens on Elements, Brand though the last background used was a Media file", async () => {
    window.localStorage.setItem("postory-backdrop-last:u1", JSON.stringify({ choice: { ref: "old", url: "https://cdn.test/old.jpg", kind: "media" }, settings: {} }))
    serve()
    open()
    await opened()
    expect(await screen.findByTestId("backdrop-preview-background")).toHaveAttribute("src", "https://cdn.test/old.jpg")
    expect(screen.getByRole("radio", { name: "Elements" })).toBeChecked()
    expect(screen.getByRole("radio", { name: "Brand" })).toBeChecked()
  })

  it("lets go of a remembered background whose file is gone", async () => {
    window.localStorage.setItem("postory-backdrop-last:u1", JSON.stringify({
      choice: { ref: "old", url: "https://cdn.test/old.jpg", kind: "element" }, settings: { padding: 11 },
    }))
    serve()
    open()
    fireEvent.error(await screen.findByTestId("backdrop-preview-background"))
    expect(apply()).toBeDisabled()
    expect(screen.getByRole("slider", { name: "Margins" })).toHaveValue("11")
    expect(screen.queryByTestId("backdrop-error")).not.toBeInTheDocument()
  })

  it("opens a framed image bare, with what it has, and takes the background off", async () => {
    serve({
      original: { ...PHOTO, id: "bare", url: "https://cdn.test/bare.png" },
      backdrop: { background_id: "bg9", background_url: "https://cdn.test/bg9.jpg", preset: null, shape: "4:5", padding: 20, corners: 10, shadow: "none" },
    })
    const requests = captureRequests()
    const { onDone, onClose } = open()
    const user = userEvent.setup()
    const remove = await screen.findByTestId("backdrop-remove")
    expect(screen.getByTestId("backdrop-preview-photo")).toHaveAttribute("src", "https://cdn.test/bare.png")
    expect(screen.getByTestId("backdrop-preview-background")).toHaveAttribute("src", "https://cdn.test/bg9.jpg")
    expect(screen.getByRole("radio", { name: "4:5" })).toBeChecked()
    expect(screen.getByRole("slider", { name: "Margins" })).toHaveValue("20")
    expect(screen.getByRole("radio", { name: "None" })).toBeChecked()
    await user.click(remove)
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    const sent = (await requests.matching("/api/media-library/backdrop")).find((request) => request.method === "POST")
    expect(sent?.jsonBody).toEqual({ image_id: "photo", background: "none" })
    expect(onDone).toHaveBeenCalledTimes(1)
    expect(analytics.capture).toHaveBeenCalledWith("backdrop_removed", { source: "media" })
  })

  it("opens a framed image on the element its background is from", async () => {
    elements.value.items = [element("Kit", "brand", [file("bg1")]), element("Office", "location", [file("bg9")])]
    serve({
      original: PHOTO,
      backdrop: { background_id: "bg9", background_url: "https://cdn.test/bg9.jpg", preset: null, shape: "auto", padding: 8, corners: 4, shadow: "soft" },
    })
    open()
    await opened()
    expect(await screen.findByRole("button", { name: "Office" })).toHaveAttribute("aria-pressed", "true")
    expect(screen.getByRole("radio", { name: "Location" })).toBeChecked()
  })

  it("keeps a background uploaded on Brand as a brand element", async () => {
    elements.value.create.mockResolvedValue({})
    serve()
    open()
    const user = userEvent.setup()
    await opened()
    await user.click(screen.getByTestId("backdrop-upload-tile"))
    act(() => uploaded.value({ id: "bgN", url: "https://cdn.test/bgN.jpg", width: 1600, height: 900, file_name: "purple-mesh_2.png", folder_id: null }))
    expect(elements.value.create).toHaveBeenCalledWith({ name: "purple mesh 2", text: "", category: "brand", assetIds: ["bgN"] })
    expect(screen.getByTestId("backdrop-preview-background")).toHaveAttribute("src", "https://cdn.test/bgN.jpg")
    expect(apply()).toBeEnabled()
    expect(screen.getByRole("radio", { name: "Elements" })).toBeChecked()
  })

  it("draws a background from a few words, keeps it as a brand element and chooses it", async () => {
    elements.value.create.mockResolvedValue({})
    serve()
    const generation = { id: "g1", status: "succeeded", error_code: null, post_id: null, model: "banana", aspect: "16:9", prompt: "", price_credits: 14, credits_charged: 14, media: null, asset_id: "ai1", asset_url: "https://cdn.test/ai1.jpg", created_at: "2026-12-22T00:00:00Z" }
    server.use(
      http.get(api("/api/images/models"), () => HttpResponse.json(MODELS)),
      http.post(api("/api/images/generate"), () => HttpResponse.json(generation)),
      http.get(api("/api/images/generations/:id"), () => HttpResponse.json(generation)),
    )
    const requests = captureRequests()
    open()
    const user = userEvent.setup()
    await opened()
    await user.click(await screen.findByTestId("backdrop-generate-tile"))
    const words = screen.getByRole("textbox", { name: "Describe the background" })
    expect(words).toHaveFocus()
    await user.type(words, "calm green hills{Enter}")
    await waitFor(() => expect(screen.getByTestId("backdrop-preview-background")).toHaveAttribute("src", "https://cdn.test/ai1.jpg"))
    const sent = (await requests.matching("/api/images/generate")).find((request) => request.method === "POST")
    expect(sent?.jsonBody).toMatchObject({ model: "banana", aspect: "16:9", source: "backdrop", prompt: expect.stringContaining("calm green hills") })
    expect(elements.value.create).toHaveBeenCalledWith(expect.objectContaining({ name: "calm green hills", category: "brand", assetIds: ["ai1"] }))
    expect(apply()).toBeEnabled()
  })

  /** The image service: one start, whose status reads `made` say when it is drawn. */
  function servesDrawing(made: () => boolean) {
    const generation = () => ({
      id: "g1", status: made() ? "succeeded" : "queued", error_code: null, post_id: null, model: "banana", aspect: "16:9", prompt: "",
      price_credits: 14, credits_charged: made() ? 14 : 0, media: null, created_at: "2026-12-22T00:00:00Z",
      asset_id: made() ? "ai1" : null, asset_url: made() ? "https://cdn.test/ai1.jpg" : null,
    })
    server.use(
      http.get(api("/api/images/models"), () => HttpResponse.json(MODELS)),
      http.post(api("/api/images/generate"), () => HttpResponse.json(generation())),
      http.get(api("/api/images/generations/:id"), () => HttpResponse.json(generation())),
    )
  }

  it("keeps the background picked after a drawn one, through another category and back", async () => {
    elements.value.items = [element("Mia", "character", [file("mia")])]
    elements.value.create.mockResolvedValue({})
    serve()
    servesDrawing(() => true)
    open()
    const user = userEvent.setup()
    await opened()
    await user.click(await screen.findByTestId("backdrop-generate-tile"))
    await user.type(screen.getByRole("textbox", { name: "Describe the background" }), "calm green hills{Enter}")
    await waitFor(() => expect(screen.getByTestId("backdrop-preview-background")).toHaveAttribute("src", "https://cdn.test/ai1.jpg"))
    await user.click(screen.getByRole("button", { name: "Ocean" }))
    await user.click(screen.getByRole("radio", { name: "Character" }))
    await user.click(screen.getByRole("radio", { name: "Brand" }))
    expect(screen.getByTestId("backdrop-generate")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Ocean" })).toHaveAttribute("aria-pressed", "true")
    expect(elements.value.create).toHaveBeenCalledTimes(1)
  })

  it("keeps a background drawn while its line was closed under the words typed for it", async () => {
    // The 2 s before a poll, cut to a few ms; every other timer runs as it is.
    const real = globalThis.setTimeout
    vi.spyOn(globalThis, "setTimeout").mockImplementation(((run: () => void, ms?: number) =>
      real(run, ms === 2000 ? 10 : ms)) as typeof setTimeout)
    elements.value.create.mockResolvedValue({})
    serve()
    let made = false
    let read = 0
    servesDrawing(() => { if (made) read += 1; return made })
    open()
    const user = userEvent.setup()
    await opened()
    await user.click(await screen.findByTestId("backdrop-generate-tile"))
    await user.type(screen.getByRole("textbox", { name: "Describe the background" }), "calm green hills{Enter}")
    await screen.findByText("Drawing your background…")
    await user.click(screen.getByTestId("backdrop-generate-tile"))
    expect(screen.queryByTestId("backdrop-generate")).not.toBeInTheDocument()
    made = true
    await waitFor(() => expect(read).toBeGreaterThan(0))
    await user.click(screen.getByTestId("backdrop-generate-tile"))
    await waitFor(() => expect(elements.value.create).toHaveBeenCalledWith(
      expect.objectContaining({ name: "calm green hills", assetIds: ["ai1"] })))
    expect(screen.getByTestId("backdrop-preview-background")).toHaveAttribute("src", "https://cdn.test/ai1.jpg")
  })

  it("offers only an upload where no image model is set up", async () => {
    serve()
    open()
    await opened()
    expect(screen.getByTestId("backdrop-own-hint")).toHaveTextContent("Upload your own background. It stays here for next time.")
    expect(screen.queryByTestId("backdrop-generate-tile")).not.toBeInTheDocument()
  })

  it("shows it in Media when there is no room for one more element", async () => {
    elements.value.items = [element("Kit", "brand", [file("bg1")])]
    elements.value.create.mockRejectedValue(new ApiError(409, { detail: "Limit", code: "element_limit_reached" }))
    serve()
    open()
    const user = userEvent.setup()
    await opened()
    await user.click(screen.getByTestId("backdrop-upload-tile"))
    act(() => uploaded.value({ id: "bgN", url: "https://cdn.test/bgN.jpg", width: 1600, height: 900, file_name: "bgN.png", folder_id: null }))
    await waitFor(() => expect(screen.getByRole("radio", { name: "Media" })).toBeChecked())
    expect(apply()).toBeEnabled()
  })

  it("refuses a file that is no image", async () => {
    serve()
    const requests = captureRequests()
    open()
    await opened()
    fireEvent.change(screen.getByTestId("backdrop-file"), { target: { files: [new File(["x"], "clip.mp4", { type: "video/mp4" })] } })
    expect(await requests.count(/upload/)).toBe(0)
    expect(apply()).toBeDisabled()
  })

  it("stays open on a refusal and says what is wrong", async () => {
    elements.value.items = [element("Kit", "brand", [file("bg1")])]
    serve()
    refuse("image_animated")
    const { onDone, onClose } = open()
    const user = userEvent.setup()
    await opened()
    await user.click(own()[0])
    await user.click(apply())
    expect(await screen.findByTestId("backdrop-error")).toHaveTextContent("An animated image can’t go on a background.")
    expect(apply()).toHaveFocus()
    expect(onDone).not.toHaveBeenCalled()
    expect(onClose).not.toHaveBeenCalled()
    expect(analytics.capture).toHaveBeenCalledWith("backdrop_failed", { source: "media", code: "image_animated" })
  })

  it("asks for another background when the chosen one was deleted", async () => {
    elements.value.items = [element("Kit", "brand", [file("bg1")])]
    serve()
    refuse("background_not_found", 404)
    open()
    const user = userEvent.setup()
    await opened()
    await user.click(own()[0])
    await user.click(apply())
    expect(await screen.findByTestId("backdrop-error")).toHaveTextContent("Choose another one.")
    expect(apply()).toBeDisabled()
  })

  it("says the original was deleted, with nothing to apply", async () => {
    serve({ original: null, backdrop: { background_id: null, background_url: null, preset: "dusk", shape: "auto", padding: 8, corners: 4, shadow: "soft" } })
    open()
    expect(await screen.findByTestId("backdrop-original-gone")).toBeInTheDocument()
    expect(apply()).toBeDisabled()
    expect(screen.queryByTestId("backdrop-remove")).not.toBeInTheDocument()
  })

  it("reads a failed image again", async () => {
    let reads = 0
    server.use(http.get(api("/api/media-library/backdrop/:id"), () => {
      reads += 1
      return reads === 1 ? HttpResponse.json({ detail: "Broken", code: "broken" }, { status: 422 }) : HttpResponse.json({ original: PHOTO, backdrop: null })
    }))
    open()
    const user = userEvent.setup()
    const failed = await screen.findByTestId("backdrop-read-failed")
    await user.click(within(failed).getByRole("button", { name: "Try again" }))
    expect(await screen.findByTestId("backdrop-picker")).toBeInTheDocument()
  })
})
