import { http, HttpResponse } from "msw"
import { beforeEach, describe, expect, it, vi } from "vitest"

import type { AiVideoGeneration, AiVideoModels } from "@/services/aiVideos"
import { api } from "@/test/msw/base"
import { captureRequests } from "@/test/msw/record"
import { server } from "@/test/msw/server"
import { renderWithProviders, screen, userEvent, waitFor } from "@/test/render"

import { AiVideoButton } from "./AiVideoButton"
import { resetAiVideoModelsCache } from "./useAiVideoGeneration"
import { resetPostVideosRead } from "./usePostVideos"

vi.mock("@/lib/analytics", () => ({ default: { capture: vi.fn() } }))

const lite = {
  id: "x-ai/grok-imagine-video-1.5-lite", label: "Grok Imagine Lite", summary: "", badges: [], people_ok: true, confirm_first: false,
  prompt_max: 2000, takes_reference_video: false, max_reference_videos: 0, max_reference_seconds: 0, takes_reference_photos: false,
  max_reference_photos: 0, takes_reference_audio: false, max_reference_audios: 0, max_reference_audio_seconds: 0, frames: ["first_frame"],
  aspects: ["9:16"], durations: [6], ui_durations: [6], resolutions: ["480p"], sizes: {}, sound: "always",
  defaults: { aspect: "9:16", duration: 6, resolution: "480p", sound: true }, prices: { "480p": { "9:16": { "6": { on: 20 } } } }, photo_extra: null,
}
const CATALOGUE = { models: [lite], upscalers: [], changers: [], default_model: lite.id, default_aspect: "9:16", ui_durations: [6], prompt_max: 2000 } as unknown as AiVideoModels

const row = (overrides: Partial<AiVideoGeneration> = {}) => ({
  id: "v1", status: "running", error_code: null, model: lite.id, prompt: "a cat surfs", aspect: "9:16", duration_s: 6, resolution: "480p",
  sound: true, price_credits: 20, credits_charged: 0, target: "post", post_id: "p1", segment_id: null, target_unplaced: false, placed: null,
  created_at: new Date().toISOString(), expected_seconds: 240, reference_videos: [], reference_photos: [], ...overrides,
}) as unknown as AiVideoGeneration

const media = { id: "m1", public_url: "https://cdn.test/v1.mp4", media_type: "video" }

/** The post page after a reload: two controls of one post, as two parts' cards would be. */
function renderPost(rows: AiVideoGeneration[], buttons = 1) {
  server.use(
    http.get(api("/api/videos/models"), () => HttpResponse.json(CATALOGUE)),
    http.get(api("/api/videos/generations"), () => HttpResponse.json({ generations: rows })),
  )
  const onGenerated = vi.fn()
  renderWithProviders(<>{Array.from({ length: buttons }, (_, i) => (
    <AiVideoButton key={i} postId="p1" ensurePostId={async () => "p1"} label="AI video" onGenerated={onGenerated} />
  ))}</>)
  return onGenerated
}

/** The 3000 ms before a poll, cut to a few; every other timer runs as it is. */
function pollSoon() {
  const real = globalThis.setTimeout
  vi.spyOn(globalThis, "setTimeout").mockImplementation(((run: () => void, ms?: number) =>
    real(run, ms === 3000 ? 10 : ms)) as typeof setTimeout)
}

describe("a post's video still being made, after a reload (MEDIA-06)", () => {
  beforeEach(() => {
    resetAiVideoModelsCache()
    resetPostVideosRead()
    localStorage.clear()
  })

  it("is shown on the post's control, followed in its window with no second start, and lands once", async () => {
    pollSoon()
    let ready = false
    server.use(http.get(api("/api/videos/generations/:id"), () => HttpResponse.json(
      ready ? row({ status: "succeeded", placed: true, media, credits_charged: 20 } as unknown as Partial<AiVideoGeneration>) : row())))
    const requests = captureRequests()
    const onGenerated = renderPost([row()], 2)
    const [first] = await screen.findAllByText("Making video…")
    expect(screen.getAllByText("Making video…")).toHaveLength(1)  // one clip, one window
    await userEvent.setup().click(first)
    expect(await screen.findByTestId("ai-video-making")).toHaveTextContent("Grok Imagine Lite is making your clip")
    expect(screen.getByTestId("ai-video-progress")).toHaveTextContent("Usually about 4 min; you can close this window.")
    expect(screen.getByTestId("ai-video-generate")).toBeDisabled()
    ready = true
    await waitFor(() => expect(onGenerated).toHaveBeenCalledTimes(1))
    expect(onGenerated).toHaveBeenCalledWith(media, null)
    expect(await requests.matching(/\/api\/videos\/generate$/)).toHaveLength(0)
  })

  it("says a clip the post could not take is in the library, and lets the next one start", async () => {
    renderPost([row({ status: "succeeded", placed: false, place_reason: "media_rules" })])
    await userEvent.setup().click(await screen.findByTestId("composer-ai-video"))
    expect(await screen.findByTestId("ai-video-notes")).toHaveTextContent("A video made for this post is in your media library")
    expect(screen.queryByText("Making video…")).toBeNull()
  })

  it("leaves another part's clip and one of an unsaved part alone", async () => {
    renderPost([row({ segment_id: "s2" }), row({ id: "v2", target_unplaced: true })])
    await userEvent.setup().click(await screen.findByTestId("composer-ai-video"))
    expect(await screen.findByTestId("ai-video-generate")).toBeInTheDocument()
    expect(screen.queryByTestId("ai-video-making")).toBeNull()
  })
})
