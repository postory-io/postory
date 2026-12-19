import { beforeEach, describe, expect, it, vi } from "vitest"

import { EMPTY_VIDEO } from "@/components/chat/cards/videoCardParts"
import { startCardVideo } from "@/components/chat/cards/videoCardRun"

import { generateAiVideo, type GenerateAiVideoInput } from "./aiVideos"

const api = vi.hoisted(() => ({ request: vi.fn<typeof import("./api").apiRequest>() }))
vi.mock("./api", async (original) => ({
  ...(await original<typeof import("./api")>()), apiRequest: api.request,
}))

beforeEach(() => {
  api.request.mockReset()
  api.request.mockResolvedValue({ id: "generation-1" })
})

const input: GenerateAiVideoInput = {
  model: "video/model", prompt: "A cat", aspect: "16:9", durationS: 8,
  resolution: "1080p", sound: true, startFrame: null, endFrame: null,
  target: { kind: "post", postId: "post-1" }, idempotencyKey: "key-1",
}

describe("generation origin", () => {
  it.each(["chat_card", "chat_offer", "post_editor", "thread_part", "media", "media_edit", "library"] as const)(
    "sends %s independently of the output destination", async (source) => {
      await generateAiVideo({ ...input, source })
      expect(api.request).toHaveBeenCalledWith("/api/videos/generate", expect.objectContaining({
        body: expect.objectContaining({ source, target: "post", post_id: "post-1" }),
      }))
    },
  )

  it.each(["post", "chat"] as const)("keeps chat origin for a %s retry with no offer", async (target) => {
    await startCardVideo({ video: { ...EMPTY_VIDEO, target, postId: "post-1" }, sessionId: "chat-1" })
    expect(api.request).toHaveBeenCalledWith("/api/videos/generate", expect.objectContaining({
      body: expect.objectContaining({ source: "chat_card", target }),
    }))
    const body = api.request.mock.calls[0][1]?.body
    expect(body).not.toHaveProperty("offer_id")
  })
})

describe("reference audio", () => {
  it("the window's Generate sends the library audio", async () => {
    await generateAiVideo({ ...input, referenceAudios: [{ kind: "library", id: "beat-1" }] })
    expect(api.request.mock.calls[0][1]?.body).toMatchObject({ reference_audios: [{ kind: "library", id: "beat-1" }] })
  })

  it("a card's Generate sends its audio back, and none to a model that follows none", async () => {
    const video = { ...EMPTY_VIDEO, referenceAudios: [{ kind: "library", id: "beat-1", seconds: 6, name: "beat.mp3" }] }
    await startCardVideo({ video, sessionId: "chat-1" })
    expect(api.request.mock.calls[0][1]?.body).toMatchObject({ reference_audios: [{ kind: "library", id: "beat-1" }] })
    await startCardVideo({ video, sessionId: "chat-1", override: { referenceAudios: [] } })
    expect(api.request.mock.calls[1][1]?.body).not.toHaveProperty("reference_audios")
  })
})
