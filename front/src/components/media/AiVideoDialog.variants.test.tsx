import { http, HttpResponse } from "msw"
import { beforeEach, describe, expect, it, vi } from "vitest"

import type { AiVideoGeneration, AiVideoModel, AiVideoModels } from "@/services/aiVideos"
import { api } from "@/test/msw/base"
import { captureRequests } from "@/test/msw/record"
import { server } from "@/test/msw/server"
import { renderWithProviders, screen, userEvent, waitFor, within } from "@/test/render"

import { AiVideoDialog, type AiVideoDialogProps } from "./AiVideoDialog"
import { resetAiVideoModelsCache } from "./useAiVideoGeneration"

vi.mock("@/lib/analytics", () => ({ default: { capture: vi.fn() } }))

const gate = vi.hoisted(() => ({ balance: null as number | null }))
vi.mock("@/contexts/CalendarGateContext", () => ({
  useOptionalCalendarGate: () => ({ creditBalance: gate.balance }),
}))

const lite = {
  id: "x-ai/grok-imagine-video-1.5-lite", label: "Grok Imagine Lite", summary: "Fastest and cheapest", badges: [],
  people_ok: true, confirm_first: false, prompt_max: 2000, takes_reference_video: false, max_reference_videos: 0,
  max_reference_seconds: 0, takes_reference_photos: false, max_reference_photos: 0, takes_reference_audio: false,
  max_reference_audios: 0, max_reference_audio_seconds: 0, frames: ["first_frame"],
  aspects: ["9:16"], durations: [6], ui_durations: [6], resolutions: ["480p"], sizes: {}, sound: "always",
  defaults: { aspect: "9:16", duration: 6, resolution: "480p", sound: true },
  prices: { "480p": { "9:16": { "6": { on: 20 } } } }, photo_extra: null,
} as unknown as AiVideoModel

const CATALOGUE = {
  models: [lite], upscalers: [], changers: [], default_model: lite.id, default_aspect: "9:16", ui_durations: [6], prompt_max: 2000,
} as unknown as AiVideoModels

function generation(overrides: Partial<AiVideoGeneration> = {}): AiVideoGeneration {
  return {
    id: "v1", status: "queued", error_code: null, model: lite.id, prompt: "a cat surfs", aspect: "9:16", duration_s: 6,
    resolution: "480p", sound: true, price_credits: 20, credits_charged: 0, target: "library", created_at: "2026-12-07T10:00:00Z",
    expected_seconds: 60, ...overrides,
  } as AiVideoGeneration
}

function renderWindow(props: Partial<AiVideoDialogProps> = {}) {
  const onGenerated = vi.fn()
  renderWithProviders(
    <AiVideoDialog
      open onOpenChange={vi.fn()} source="library" target={{ kind: "post", ensurePostId: async () => "p1" }} prefill={{ prompt: "a cat surfs" }}
      onGenerated={onGenerated} {...props}
    />,
  )
  return { onGenerated }
}

/** The 3000 ms before a poll, cut to a few; every other timer runs as it is. */
function pollSoon() {
  const real = globalThis.setTimeout
  vi.spyOn(globalThis, "setTimeout").mockImplementation(((run: () => void, ms?: number) =>
    real(run, ms === 3000 ? 10 : ms)) as typeof setTimeout)
}

describe("the Generate video window's Variants", () => {
  beforeEach(() => {
    resetAiVideoModelsCache()
    localStorage.clear()
    server.use(http.get(api("/api/videos/models"), () => HttpResponse.json(CATALOGUE)))
  })


  it("checks the balance against every take", async () => {
    gate.balance = 50
    try {
      renderWindow()
      const variants = within(await screen.findByTestId("ai-variants"))
      expect(screen.getByTestId("ai-video-generate")).toBeEnabled()
      await userEvent.setup().click(variants.getByRole("radio", { name: "3" }))
      expect(await screen.findByTestId("ai-video-buy-credits")).toBeInTheDocument()
    } finally {
      gate.balance = null
    }
  })

  it("on a post, holds Variants to its free places for a video", async () => {
    renderWindow({ target: { kind: "post", ensurePostId: async () => "p1" }, freePlaces: 1 })
    const variants = within(await screen.findByTestId("ai-variants"))
    expect(variants.getByRole("radio", { name: "1" })).toBeEnabled()
    expect(variants.getByRole("radio", { name: "2" })).toBeDisabled()
    expect(screen.getByTestId("ai-variants-cap")).toHaveTextContent("Only 1 fits this post")
  })

  it("offers none in a chat card's window: the card's one video", async () => {
    renderWindow({ target: { kind: "post", ensurePostId: async () => "p1", offerId: "o1" } })
    await screen.findByTestId("ai-video-generate")
    expect(screen.queryByTestId("ai-variants")).toBeNull()
  })
})

describe("a reference video in the models' prices (MEDIA-11)", () => {
  beforeEach(() => {
    resetAiVideoModelsCache()
    localStorage.clear()
  })

  it("each row counts what its model takes of it, the picked one as Generate, and one line says what it adds", async () => {
    const wan = {
      ...lite, id: "alibaba/happywan", chat_key: "happywan", label: "HappyWan", takes_reference_video: true, max_reference_videos: 5, max_reference_seconds: 45,
      prices: { "480p": { "9:16": { "6": { on: 30 } } } }, reference_prices: { "480p": { "9:16": { "14": 90 } } },
    } as unknown as AiVideoModel
    server.use(http.get(api("/api/videos/models"), () => HttpResponse.json({ ...CATALOGUE, models: [wan, lite], default_model: wan.id })))
    renderWindow({ prefill: { prompt: "a cat surfs", model: wan.id, references: [{ id: "r1", url: null, seconds: 8 }] } })
    const models = within(await screen.findByTestId("ai-video-models"))
    expect(models.getByRole("radio", { name: /HappyWan/ })).toHaveTextContent("90 credits")
    // It follows no reference video, so it leaves it out and costs the clip alone.
    expect(models.getByRole("radio", { name: /Grok Imagine Lite/ })).toHaveTextContent("20 credits")
    expect(screen.getByTestId("ai-video-generate")).toHaveTextContent(/up to 90 credits$/)
    expect(screen.getByTestId("ai-video-references-add")).toHaveTextContent("The reference video adds 60 credits.")
  })
})
