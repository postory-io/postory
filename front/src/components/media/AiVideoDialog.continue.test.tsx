import { http, HttpResponse } from "msw"
import { beforeEach, describe, expect, it, vi } from "vitest"

import type { AiVideoGeneration, AiVideoModel, AiVideoModels } from "@/services/aiVideos"
import { api } from "@/test/msw/base"
import { server } from "@/test/msw/server"
import { renderWithProviders, screen, userEvent } from "@/test/render"

import { AiVideoDialog, type AiVideoDialogProps } from "./AiVideoDialog"
import { resetAiVideoModelsCache } from "./useAiVideoGeneration"

vi.mock("@/lib/analytics", () => ({ default: { capture: vi.fn() } }))
vi.mock("@/contexts/CalendarGateContext", () => ({ useOptionalCalendarGate: () => ({ creditBalance: null }) }))

/** A model that continues a video on its last frame and one more to switch to. */
function model(id: string, label: string): AiVideoModel {
  return {
    id, label, summary: "", badges: [], continues_by: "frame",
    people_ok: true, confirm_first: false, prompt_max: 2000, takes_reference_video: false, max_reference_videos: 0,
    max_reference_seconds: 0, takes_reference_photos: false, max_reference_photos: 0, takes_reference_audio: false,
    max_reference_audios: 0, max_reference_audio_seconds: 0, frames: ["first_frame"],
    aspects: ["9:16"], durations: [6], ui_durations: [6], resolutions: ["480p"], sizes: {}, sound: "always",
    defaults: { aspect: "9:16", duration: 6, resolution: "480p", sound: true },
    prices: { "480p": { "9:16": { "6": { on: 20 } } } }, photo_extra: null,
  } as unknown as AiVideoModel
}
const grok = model("x-ai/grok-imagine-video-1.5-lite", "Grok Imagine Lite")
const other = model("m/other", "Other Model")
const CATALOGUE = {
  models: [grok, other], upscalers: [], changers: [], default_model: grok.id, default_aspect: "9:16", ui_durations: [6], prompt_max: 2000,
} as unknown as AiVideoModels

function renderWindow(props: Partial<AiVideoDialogProps> = {}) {
  renderWithProviders(
    <AiVideoDialog
      open onOpenChange={vi.fn()} source="library" target={{ kind: "post", ensurePostId: async () => "p1" }}
      prefill={{ prompt: "a cat surfs", model: grok.id }} {...props}
    />,
  )
}

/** The 3000 ms before a poll, cut to a few; every other timer runs as it is. */
function pollSoon() {
  const real = globalThis.setTimeout
  vi.spyOn(globalThis, "setTimeout").mockImplementation(((run: () => void, ms?: number) =>
    real(run, ms === 3000 ? 10 : ms)) as typeof setTimeout)
}

describe("the Generate video window", () => {
  beforeEach(() => {
    resetAiVideoModelsCache()
    localStorage.clear()
    server.use(http.get(api("/api/videos/models"), () => HttpResponse.json(CATALOGUE)))
  })

  it("says a last-frame continuation takes no start photo, not the frame-and-references line", async () => {
    renderWindow({
      prefill: {
        prompt: "the cat jumps", model: grok.id,
        continueVideo: { id: "11111111-1111-4111-8111-111111111111", url: "https://cdn.test/a.mp4", seconds: 6 },
        startPhoto: { ref: { id: "22222222-2222-4222-8222-222222222222", kind: "library" }, url: "https://cdn.test/a.jpg" },
      },
    })
    expect(await screen.findByTestId("ai-video-continue-with-frame")).toHaveTextContent("starts on the video's last frame")
    expect(screen.queryByTestId("ai-video-frame-with-references")).toBeNull()
    expect(screen.getByTestId("ai-video-generate")).toBeDisabled()
  })

  it("drops a failure's line once another model is picked", async () => {
    pollSoon()
    server.use(
      http.post(api("/api/videos/generate"), () => HttpResponse.json({
        id: "v1", status: "queued", error_code: null, model: grok.id, prompt: "a cat surfs", aspect: "9:16", duration_s: 6,
        resolution: "480p", sound: true, price_credits: 20, credits_charged: 0, target: "post",
        created_at: "2026-12-07T10:00:00Z", expected_seconds: 60,
      } as AiVideoGeneration, { status: 202 })),
      http.get(api("/api/videos/generations/:id"), () => HttpResponse.json({
        id: "v1", status: "failed", error_code: "provider_error", model: grok.id, prompt: "a cat surfs", aspect: "9:16",
        duration_s: 6, resolution: "480p", sound: true, price_credits: 20, credits_charged: 0, target: "post",
        created_at: "2026-12-07T10:00:00Z", expected_seconds: 60,
      } as AiVideoGeneration)),
    )
    renderWindow()
    const user = userEvent.setup()
    await user.click(await screen.findByTestId("ai-video-generate"))
    expect(await screen.findByTestId("ai-video-failed")).toBeInTheDocument()
    await user.click(screen.getByRole("radio", { name: /Other Model/ }))
    expect(screen.queryByTestId("ai-video-failed")).toBeNull()
    // Back on the model it failed on, its line is there again.
    await user.click(screen.getByRole("radio", { name: /Grok Imagine Lite/ }))
    expect(screen.getByTestId("ai-video-failed")).toBeInTheDocument()
  })
})
