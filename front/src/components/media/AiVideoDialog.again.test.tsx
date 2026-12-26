/** The Generate video window after a press that made nothing: a lost answer, a refused real person. */
import { http, HttpResponse } from "msw"
import { beforeEach, describe, expect, it, vi } from "vitest"

import type { AiVideoGeneration, AiVideoModel, AiVideoModels, AiVideoQuote } from "@/services/aiVideos"
import { api } from "@/test/msw/base"
import { captureRequests } from "@/test/msw/record"
import { server } from "@/test/msw/server"
import { renderWithProviders, screen, userEvent, waitFor } from "@/test/render"

import { AiVideoDialog, type AiVideoDialogProps } from "./AiVideoDialog"
import { resetAiVideoModelsCache } from "./useAiVideoGeneration"

vi.mock("@/lib/analytics", () => ({ default: { capture: vi.fn() } }))
vi.mock("@/lib/reportClientError", async (original) => ({ ...(await original<object>()), reportClientError: vi.fn() }))
const gate = vi.hoisted(() => ({ balance: null as number | null }))
vi.mock("@/contexts/CalendarGateContext", () => ({ useOptionalCalendarGate: () => ({ creditBalance: gate.balance }) }))
const openBuyCredits = vi.hoisted(() => vi.fn())
vi.mock("@/components/billing/BillingLimitProvider", async () =>
  (await import("@/test/fakes/billing")).billingProviderMock(() => ({ openBuyCredits })))

const model = (id: string, label: string, price: number, over: object = {}) => ({
  id, label, summary: "", badges: [], people_ok: false, confirm_first: false, prompt_max: 2000, takes_reference_video: false,
  max_reference_videos: 0, max_reference_seconds: 0, takes_reference_photos: false, max_reference_photos: 0,
  takes_reference_audio: false, max_reference_audios: 0, max_reference_audio_seconds: 0, frames: ["first_frame"],
  aspects: ["9:16"], durations: [6], ui_durations: [6], resolutions: ["480p"], sizes: {}, sound: "always",
  defaults: { aspect: "9:16", duration: 6, resolution: "480p", sound: true },
  prices: { "480p": { "9:16": { "6": { on: price } } } }, photo_extra: null, ...over,
}) as unknown as AiVideoModel
const main = model("m/main", "Main", 20)
const people = model("m/people", "People Lite", 60, { people_ok: true })
const CATALOGUE = {
  models: [main, people], upscalers: [], changers: [], default_model: main.id, people_model: people.id, default_aspect: "9:16",
  ui_durations: [6], prompt_max: 2000,
} as unknown as AiVideoModels

const video = (over: Partial<AiVideoGeneration> = {}) => ({
  id: "v1", status: "queued", error_code: null, model: main.id, prompt: "", aspect: "9:16", duration_s: 6, resolution: "480p",
  sound: true, price_credits: 20, credits_charged: 0, target: "library", created_at: "2026-12-07T10:00:00Z", expected_seconds: 60, ...over,
}) as AiVideoGeneration

function open(prefill: AiVideoDialogProps["prefill"]) {
  const requests = captureRequests()
  renderWithProviders(
    <AiVideoDialog open onOpenChange={vi.fn()} source="library" target={{ kind: "post", ensurePostId: async () => "p1" }} prefill={prefill} onGenerated={vi.fn()} />,
  )
  const starts = async () => (await requests.matching(/\/api\/videos\/generate$/)).map((r) => r.jsonBody as Record<string, unknown>)
  const user = userEvent.setup()
  /** Generate, once the models are read. */
  const generate = async () => {
    await waitFor(() => expect(screen.getByTestId("ai-video-generate")).toBeEnabled())
    await user.click(screen.getByTestId("ai-video-generate"))
  }
  return { user, starts, generate }
}

beforeEach(() => {
  resetAiVideoModelsCache()
  localStorage.clear()
  gate.balance = null
  openBuyCredits.mockReset()
  server.use(http.get(api("/api/videos/models"), () => HttpResponse.json(CATALOGUE)))
})

describe("a start whose answer was lost", () => {
  it("goes again as it went, though its price read failed then and works now", async () => {
    let priced = false
    let quotes = 0
    let answered = false
    server.use(
      http.post(api("/api/videos/quote"), () => {
        if (!priced) return HttpResponse.json({ detail: "boom" }, { status: 500 })
        quotes += 1
        return HttpResponse.json({
          model: main.id, price_credits: 20, reference_photos: [{ kind: "library", id: "cafe-photo", url: null }], reference_videos: [],
          reference_audios: [], element_map: [], left_out: [], max_reference_photos: 0,
        } as AiVideoQuote)
      }),
      http.post(api("/api/videos/generate"), () => {
        if (answered) return HttpResponse.json(video(), { status: 202 })
        answered = true
        return HttpResponse.json({ detail: "Bad gateway" }, { status: 502 })
      }),
      http.get(api("/api/videos/generations/:id"), () => HttpResponse.json(video())),
    )
    const { starts, generate } = open({ prompt: "a cat in @cafe", model: main.id })
    await generate()
    const failed = await screen.findByTestId("ai-video-failed")
    expect(failed).toHaveTextContent("Something went wrong. Try again.")
    expect(failed).not.toHaveTextContent("Nothing was charged")

    priced = true
    await generate()
    expect(await screen.findByTestId("ai-video-progress")).toBeInTheDocument()
    expect(quotes).toBeGreaterThan(0)
    const [first, second] = await starts()
    expect(first).toHaveProperty("idempotency_key")
    expect(second).toEqual(first)
  })
})

describe("a refused real person", () => {
  const PHOTO = { ref: { id: "22222222-2222-4222-8222-222222222222", kind: "library" as const }, url: "https://cdn.test/a.jpg" }

  beforeEach(() => {
    server.use(http.post(api("/api/videos/generate"), () =>
      HttpResponse.json(video({ status: "failed", error_code: "real_person_refused" }), { status: 202 })))
  })


  it("short of credits for the people model, offers to buy the difference", async () => {
    gate.balance = 30
    const { user, generate } = open({ prompt: "she waves", model: main.id, startPhoto: PHOTO })
    await generate()
    await user.click(await screen.findByTestId("ai-video-buy-credits"))
    expect(openBuyCredits).toHaveBeenCalledWith({ neededCredits: 30 })
    expect(screen.queryByTestId("ai-video-fallback")).toBeNull()
  })
})
