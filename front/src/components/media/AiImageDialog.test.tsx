import { StrictMode } from "react"
import { describe, expect, it, vi } from "vitest"
import { http, HttpResponse } from "msw"

import type { AiImageGeneration, AiImageModels } from "@/services/aiImages"
import { CREDITS_SPENT_EVENT } from "@/services/usage"
import { api } from "@/test/msw/base"
import { captureRequests } from "@/test/msw/record"
import { server } from "@/test/msw/server"
import { renderWithProviders, screen, userEvent, waitFor, within } from "@/test/render"
import { deferred } from "@/test/support/deferred"

import analytics from "@/lib/analytics"
import { uploadChatPhoto } from "@/services/chatAttachments"
import { jpegFile } from "@/test/fakes/files"

import { AiImageDialog, type AiImageDialogProps } from "./AiImageDialog"

vi.mock("@/services/chatAttachments", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/chatAttachments")>()),
  uploadChatPhoto: vi.fn(),
}))
vi.mock("@/lib/imageProcessing", () => ({ processImage: vi.fn(async (file: File) => file) }))
vi.mock("@/lib/analytics", () => ({ default: { capture: vi.fn() } }))

const gate = vi.hoisted(() => ({ balance: null as number | null }))
vi.mock("@/contexts/CalendarGateContext", () => ({
  useOptionalCalendarGate: () => ({ creditBalance: gate.balance }),
}))

const MATCH = ["1:1", "4:5", "16:9", "3:4", "4:3", "9:16", "2:3", "3:2"]
const model = (id: string, label: string, price: number, withPhotos: number) => ({
  id, label, price_credits: price, price_credits_with_photos: withPhotos, max_references: 3, match_aspects: MATCH,
  resolutions: [{ id: "1K", side: 1024, price_credits: price, price_credits_with_photos: withPhotos }], default_resolution: "1K",
})
const MODELS: AiImageModels = {
  models: [
    model("google/gemini-nano-banana-3", "Nano Banana 3", 14, 14),
    model("openai/gpt-image-2.6-flare", "GPT Image 2.6", 60, 84),
    model("x-ai/grok-imagine-image-2.0", "Grok Imagine Image 2.0", 15, 30),
    model("bytedance-seed/seedream-5-5", "Seedream 5.5", 13, 21),
  ],
  default_model: "google/gemini-nano-banana-3",
  aspects: ["1:1", "4:5", "16:9"],
  match_aspects: MATCH,
  prompt_max: 2000,
}

function generation(overrides: Partial<AiImageGeneration> = {}): AiImageGeneration {
  return {
    id: "g1",
    status: "queued",
    error_code: null,
    post_id: "p1",
    model: "google/gemini-nano-banana-3",
    aspect: "1:1",
    prompt: "a lime",
    price_credits: 14,
    credits_charged: 0,
    media: null,
    created_at: "2026-11-15T10:00:00Z",
    ...overrides,
  }
}

const MEDIA = {
  id: "m1",
  public_url: "https://cdn.test/u/p1/m1.jpg",
  media_type: "image" as const,
  mime_type: "image/jpeg",
  file_size: 1000,
  file_name: "ai-image-g1.jpg",
  status: "uploaded" as const,
  position: 0,
  uploaded_at: null,
  expires_at: null,
  alt_text: null,
}

function renderDialog(props: Partial<AiImageDialogProps> = {}, models: AiImageModels = MODELS) {
  const onGenerated = vi.fn()
  const ensurePostId = vi.fn(async () => "p1")
  server.use(http.get(api("/api/images/models"), () => HttpResponse.json(models)))
  renderWithProviders(
    <AiImageDialog open onOpenChange={vi.fn()} ensurePostId={ensurePostId} onGenerated={onGenerated} {...props} />,
  )
  return { onGenerated, ensurePostId }
}

/** The 2000 ms before a poll, cut to a few; every other timer runs as it is. */
function pollSoon() {
  const real = globalThis.setTimeout
  vi.spyOn(globalThis, "setTimeout").mockImplementation(((run: () => void, ms?: number) =>
    real(run, ms === 2000 ? 10 : ms)) as typeof setTimeout)
}

/** The model rows of the list (the window's left column). */
const modelRows = async () => within(await screen.findByTestId("ai-image-model")).getAllByRole("radio")

describe("AiImageDialog", () => {
  it("keeps an unavailable subscription choice until the user explicitly chooses an API image model", async () => {
    renderDialog({ prefill: { prompt: "a lime", model: "codex-subscription-image" } })
    const user = userEvent.setup()
    const models = await screen.findByTestId("ai-image-models")
    expect(await within(models).findByText("This model is unavailable. Choose another model.")).toBeInTheDocument()
    expect(screen.getByTestId("ai-image-generate")).toBeDisabled()
    await user.click((await modelRows())[0])
    await waitFor(() => expect(screen.getByTestId("ai-image-generate")).toBeEnabled())
    expect(within(models).queryByText("This model is unavailable. Choose another model.")).not.toBeInTheDocument()
  })
  it("generates and regenerates free images at a negative balance while paid images remain blocked", async () => {
    gate.balance = -5
    const subscription = model("codex-subscription-image", "ChatGPT Images (subscription)", 0, 0)
    let made = 0
    server.use(
      http.post(api("/api/images/generate"), () => {
        made += 1
        return HttpResponse.json(generation({ id: `free-${made}`, status: "succeeded", model: subscription.id,
          price_credits: 0, media: { ...MEDIA, id: `free-media-${made}` } }), { status: 202 })
      }),
    )
    renderDialog({ prefill: { prompt: "a lime", model: subscription.id } }, { ...MODELS,
      models: [subscription, ...MODELS.models], default_model: subscription.id })
    try {
      const user = userEvent.setup()
      const section = await screen.findByTestId("ai-image-model-section-codex")
      expect(within(section).getByRole("radio")).toHaveAttribute("aria-checked", "true")
      const generate = await screen.findByTestId("ai-image-generate")
      await waitFor(() => expect(generate).toBeEnabled())
      expect(screen.queryByTestId("ai-image-short")).not.toBeInTheDocument()
      await user.click(generate)
      const regenerate = await screen.findByTestId("ai-image-regenerate")
      expect(regenerate).toBeEnabled()
      await user.click(regenerate)
      await waitFor(() => expect(made).toBe(2))
      await user.click(await screen.findByTestId("ai-image-edit"))
      await user.click(screen.getByRole("radio", { name: /Nano Banana 3/ }))
      expect(await screen.findByTestId("ai-image-short")).toBeInTheDocument()
      expect(screen.queryByTestId("ai-image-generate")).not.toBeInTheDocument()
      expect(made).toBe(2)
    } finally {
      gate.balance = null
    }
  })




  it("Regenerate after an edit starts again from the replaced image's library copy, in place of the newest", async () => {
    let made = 0
    server.use(
      http.post(api("/api/images/generate"), () => {
        made += 1
        const replaced = made === 1 ? "m0" : `m${made}`
        return HttpResponse.json(generation({
          id: `g${made}`, status: "succeeded", credits_charged: 12, replace_media_id: replaced,
          media: { ...MEDIA, id: `m${made + 1}`, asset_id: `a${made + 1}` },
        }), { status: 202 })
      }),
      http.post(api("/api/chat-attachments/from-library"), () => HttpResponse.json({
        id: "copy0", url: "https://cdn.test/copy0.jpg", mime_type: "image/jpeg", file_size: 9, width: 4, height: 3,
      })),
    )
    const requests = captureRequests()
    renderDialog({
      prefill: {
        photos: [{ ref: { kind: "post_media", id: "m0" }, url: "https://cdn.test/m0.jpg", assetId: "a0" }],
        editing: true, replaceMediaId: "m0", source: "edit_with_ai",
      },
    })
    const user = userEvent.setup()
    await screen.findByTestId("ai-image-model")
    await user.type(screen.getByTestId("ai-image-prompt"), "rainy night")
    await user.click(screen.getByTestId("ai-image-generate"))
    await user.click(await screen.findByTestId("ai-image-regenerate"))
    await waitFor(async () => expect(await requests.matching(/\/api\/images\/generate$/)).toHaveLength(2))
    await waitFor(() => expect(screen.getByTestId("ai-image-regenerate")).toBeEnabled())
    await user.click(screen.getByTestId("ai-image-regenerate"))
    await waitFor(async () => expect(await requests.matching(/\/api\/images\/generate$/)).toHaveLength(3))
    const [first, second, third] = await requests.matching(/\/api\/images\/generate$/)
    expect(first.jsonBody).toMatchObject({ references: [{ kind: "post_media", id: "m0" }], replace_media_id: "m0" })
    // m0 is off the post now: its library copy (a chat photo) is the base; the new one replaces m2, then m3.
    expect(second.jsonBody).toMatchObject({
      prompt: "rainy night", references: [{ kind: "chat_photo", id: "copy0" }], replace_media_id: "m2", source: "result_regenerate",
    })
    expect(third.jsonBody).toMatchObject({ references: [{ kind: "chat_photo", id: "copy0" }], replace_media_id: "m3" })
    expect(await requests.matching(/\/api\/chat-attachments\/from-library$/)).toHaveLength(1)
    const [copy] = await requests.matching(/\/api\/chat-attachments\/from-library$/)
    expect(copy.jsonBody).toEqual({ asset_id: "a0" })
  })

  it("at the model's most photos Add photo is disabled and says why; a further file is refused, none dropped", async () => {
    vi.mocked(uploadChatPhoto).mockClear()
    renderDialog({
      prefill: {
        photos: ["m0", "m1", "m2"].map((id) => ({ ref: { kind: "post_media" as const, id }, url: `https://cdn.test/${id}.jpg` })),
      },
    })
    await screen.findByTestId("ai-image-model")
    expect(screen.getByTestId("ai-image-add-photo")).toBeDisabled()
    expect(screen.getByTestId("ai-image-photos-full")).toHaveTextContent("3 photos is the most — remove one to add another.")
    const user = userEvent.setup({ applyAccept: false })
    await user.upload(screen.getByTestId("ai-image-photo-input"), jpegFile(1000, "fourth.jpg"))
    expect(screen.getAllByTestId("ai-image-photo")).toHaveLength(3)
    expect(screen.getByText("At most 3 photos — the rest were not added.")).toBeInTheDocument()
    expect(uploadChatPhoto).not.toHaveBeenCalled()
  })

  it("counts one opening under StrictMode's double effect", async () => {
    vi.mocked(analytics.capture).mockClear()
    server.use(http.get(api("/api/images/models"), () => HttpResponse.json(MODELS)))
    renderWithProviders(
      <StrictMode>
        <AiImageDialog open onOpenChange={vi.fn()} ensurePostId={vi.fn(async () => "p1")} onGenerated={vi.fn()} />
      </StrictMode>,
    )
    await screen.findByTestId("ai-image-model")
    expect(vi.mocked(analytics.capture).mock.calls.filter(([event]) => event === "ai_image_opened")).toHaveLength(1)
  })



  it("sends the part's current text; the result shows the prompt the writer drew, Regenerate the user's words", async () => {
    pollSoon()
    const drawn = "The Saturn V lifting off from Launch Pad 39A at dawn, no text"
    server.use(
      http.post(api("/api/images/generate"), () => HttpResponse.json(generation(), { status: 202 })),
      http.get(api("/api/images/generations/g1"), () =>
        HttpResponse.json(generation({ status: "succeeded", credits_charged: 6, media: MEDIA, sent_prompt: drawn }))),
    )
    const requests = captureRequests()
    let text = "Apollo 11, start to finish."
    renderDialog({ postText: () => text })
    const user = userEvent.setup()
    await screen.findByTestId("ai-image-model")
    expect(screen.getByTestId("ai-image-subtitle")).toHaveTextContent("Describe the picture or ask for one that fits your post.")
    expect(screen.getByTestId("ai-image-prompt")).toHaveAttribute("placeholder", "A cup of coffee on a wooden desk, or: an image that fits this post")
    await user.type(screen.getByTestId("ai-image-prompt"), "a fitting image for this post")
    await user.click(screen.getByTestId("ai-image-generate"))

    expect(await screen.findByTestId("generated-image-prompt")).toHaveTextContent(drawn)
    expect(screen.getByRole("heading", { name: "Prompt sent" })).toBeInTheDocument()
    // Read at each Generate: an edit of the post since goes with the next one.
    text = "Apollo 11, edited."
    await user.click(screen.getByTestId("ai-image-regenerate"))
    await waitFor(async () => expect(await requests.matching(/\/api\/images\/generate$/)).toHaveLength(2))
    const [first, second] = await requests.matching(/\/api\/images\/generate$/)
    expect(first.jsonBody).toMatchObject({ prompt: "a fitting image for this post", post_text: "Apollo 11, start to finish." })
    expect(second.jsonBody).toMatchObject({ prompt: "a fitting image for this post", post_text: "Apollo 11, edited." })
  })



  it("says when the hourly limit frees a start, not that something went wrong", async () => {
    server.use(
      http.post(api("/api/images/generate"), () =>
        HttpResponse.json(
          { detail: "Rate limit exceeded (30 per 1 hour). Please wait and try again.", code: "rate_limited", retry_after: 1800 },
          { status: 429 },
        ),
      ),
    )
    const before = Date.now()
    renderDialog({ prefill: { prompt: "something" } })
    const user = userEvent.setup()
    await screen.findByTestId("ai-image-model")
    await user.click(screen.getByTestId("ai-image-generate"))
    const failed = await screen.findByTestId("ai-image-failed")
    expect(failed).toHaveTextContent(/^Too many images this hour — try again at \d{1,2}:\d{2}/)
    expect(failed).not.toHaveTextContent("Something went wrong")
    const at = new Date(before + 1800 * 1000)
    const hhmm = at.toLocaleTimeString("en", { hour: "2-digit", minute: "2-digit" })
    const later = new Date(before + 1800 * 1000 + 60_000).toLocaleTimeString("en", { hour: "2-digit", minute: "2-digit" })
    expect([hhmm, later].some((t) => failed.textContent?.includes(t))).toBe(true)
  })


  it("on a post: the button's source, then the result's Edit, go with the requests", async () => {
    vi.mocked(analytics.capture).mockClear()
    server.use(
      http.post(api("/api/images/generate"), () =>
        HttpResponse.json(generation({ status: "succeeded", credits_charged: 12, media: MEDIA }), { status: 202 }),
      ),
    )
    const requests = captureRequests()
    renderDialog({ source: "post_editor" })
    const user = userEvent.setup()
    await screen.findByTestId("ai-image-model")
    expect(analytics.capture).toHaveBeenCalledWith("ai_image_opened", {
      source: "post_editor", mode: "direct", photos_prefilled: false,
    })
    await user.type(screen.getByTestId("ai-image-prompt"), "a lime")
    await user.click(screen.getByTestId("ai-image-generate"))
    await screen.findByTestId("ai-image-result")
    await user.click(screen.getByTestId("ai-image-edit"))
    await user.type(screen.getByTestId("ai-image-prompt"), "darker")
    await user.click(screen.getByTestId("ai-image-generate"))
    await waitFor(async () => expect(await requests.matching(/\/api\/images\/generate$/)).toHaveLength(2))
    const [first, second] = await requests.matching(/\/api\/images\/generate$/)
    expect(first.jsonBody).toMatchObject({ source: "post_editor" })
    expect(second.jsonBody).toMatchObject({ source: "result_edit", prompt: "darker" })
    // An Edit inside the open dialog is no new opening.
    expect(vi.mocked(analytics.capture).mock.calls.filter(([event]) => event === "ai_image_opened")).toHaveLength(1)
  })



  it("an Edit of a post's image may make one more take than the free places: the first takes the old one's place", async () => {
    renderDialog({ freePlaces: 1, prefill: { photos: [{ ref: { kind: "post_media", id: "m0" }, url: "https://cdn.test/m0.jpg" }], editing: true, replaceMediaId: "m0" } })
    await screen.findByTestId("ai-image-model")
    const variants = within(screen.getByTestId("ai-variants"))
    expect(variants.getByRole("radio", { name: "2" })).toBeEnabled()
    expect(variants.getByRole("radio", { name: "3" })).toBeDisabled()
  })

  it("with no cap on places, offers every count and checks the balance against all of them", async () => {
    gate.balance = 30
    try {
      renderDialog({ prefill: { prompt: "a lime" } })
      await screen.findByTestId("ai-image-model")
      const variants = within(screen.getByTestId("ai-variants"))
      expect(variants.getByRole("radio", { name: "4" })).toBeEnabled()
      expect(screen.queryByTestId("ai-variants-cap")).toBeNull()
      expect(screen.getByTestId("ai-image-generate")).toBeEnabled()
      const user = userEvent.setup()
      await user.click(variants.getByRole("radio", { name: "3" }))
      // 3 × 14 = 42 > 30: Buy credits takes Generate's place.
      expect(await screen.findByTestId("ai-image-buy-credits")).toBeInTheDocument()
      expect(screen.getByTestId("ai-image-short")).toBeInTheDocument()
    } finally {
      gate.balance = null
    }
  })

  it("starts every opening at one take: the count is never remembered", async () => {
    server.use(http.get(api("/api/images/models"), () => HttpResponse.json(MODELS)))
    const props = { onOpenChange: vi.fn(), ensurePostId: vi.fn(async () => "p1"), onGenerated: vi.fn() }
    const { rerender } = renderWithProviders(<AiImageDialog open {...props} />)
    await screen.findByTestId("ai-image-model")
    await userEvent.setup().click(within(screen.getByTestId("ai-variants")).getByRole("radio", { name: "4" }))
    expect(within(screen.getByTestId("ai-variants")).getByRole("radio", { name: "4" })).toHaveAttribute("aria-checked", "true")
    rerender(<AiImageDialog open={false} {...props} />)
    rerender(<AiImageDialog open {...props} />)
    await waitFor(() => expect(within(screen.getByTestId("ai-variants")).getByRole("radio", { name: "1" })).toHaveAttribute("aria-checked", "true"))
  })
})
