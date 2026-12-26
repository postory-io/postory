/** A video start whose answer was lost may be running and paid for: asked again, it is the same start. */
import { act, renderHook } from "@testing-library/react"
import { http, HttpResponse } from "msw"
import { beforeEach, expect, it, vi } from "vitest"

import { generateAiVideo, type AiVideoGeneration } from "@/services/aiVideos"
import { ApiError } from "@/services/api"
import { api } from "@/test/msw/base"
import { captureRequests } from "@/test/msw/record"
import { server } from "@/test/msw/server"

import { useAiVideoGeneration } from "./useAiVideoGeneration"

vi.mock("@/services/aiVideos", async (original) => ({ ...(await original<object>()), generateAiVideo: vi.fn() }))
// The request's own retries stay, their waits (2.7 s) go.
vi.mock("@/services/apiRetry", async (original) => ({ ...(await original<object>()), NETWORK_RETRY_DELAYS_MS: [0, 0] }))
vi.mock("@/lib/reportClientError", async (original) => ({ ...(await original<object>()), reportClientError: vi.fn() }))

const lost = () => new TypeError("Failed to fetch")
const refused = (status: number, code: string) => new ApiError(status, { code }, { body: { code } })
const made = { id: "v1", status: "succeeded", credits_charged: 20 } as AiVideoGeneration
const sent = () => vi.mocked(generateAiVideo).mock.calls.map(([input]) => input)
const keys = () => sent().map((input) => input.idempotencyKey)

type Start = ReturnType<typeof useAiVideoGeneration>["start"]
/** Presses one after another, each a `start` of its own. */
function openWindow() {
  const { result } = renderHook(() => useAiVideoGeneration(false))
  return (...args: unknown[]) => act(async () => { await result.current.start(...(args as unknown as Parameters<Start>)) })
}

beforeEach(() => { vi.mocked(generateAiVideo).mockReset() })

it("sends the key of the lost start again for the same ask, a new one for another", async () => {
  vi.mocked(generateAiVideo).mockRejectedValue(lost())
  const start = openWindow()
  await start({ prompt: "A cat" })
  await start({ prompt: "A cat" })
  await start({ prompt: "A dog" })
  expect(keys()[1]).toBe(keys()[0])
  expect(keys()[2]).not.toBe(keys()[0])
})

it.each([
  ["the hourly limit", refused(429, "rate_limited")],
  ["view mode", refused(403, "subscription_required")],
  ["a queue that took no job", refused(503, "queue_unavailable")],
])("keeps the lost start's key past %s, which does not say whether it is running; an answer frees it", async (_name, between) => {
  vi.mocked(generateAiVideo).mockRejectedValueOnce(lost()).mockRejectedValueOnce(between).mockResolvedValue(made)
  const start = openWindow()
  for (let press = 0; press < 4; press += 1) await start({ prompt: "A cat" })
  expect(new Set(keys().slice(0, 3)).size).toBe(1)
  expect(keys()[3]).not.toBe(keys()[0])
})

it("takes a new key after a coded refusal: the server found nothing under the old one", async () => {
  vi.mocked(generateAiVideo).mockRejectedValueOnce(refused(422, "aspect_not_supported"))
    .mockRejectedValueOnce(refused(403, "credit_limit")).mockResolvedValue(made)
  const start = openWindow()
  for (let press = 0; press < 3; press += 1) await start({ prompt: "A cat" })
  expect(new Set(keys()).size).toBe(3)
})

it("sends the lost start as it was sent, though the quote's references differ at the next press", async () => {
  vi.mocked(generateAiVideo).mockRejectedValueOnce(lost()).mockResolvedValue(made)
  const start = openWindow()
  const own = { prompt: "@cafe at dawn", referencePhotos: [] }
  await start(own, own)
  await start({ ...own, referencePhotos: [{ kind: "library", id: "cafe" }], elementReferences: false }, own)
  expect(sent()[1]).toEqual(sent()[0])
})

it("replays one key through the request's own network retries and the next press", async () => {
  const real = await vi.importActual<typeof import("@/services/aiVideos")>("@/services/aiVideos")
  vi.mocked(generateAiVideo).mockImplementation(real.generateAiVideo)
  let calls = 0
  // Lost at the first press and at both its retries, answered at the second press.
  server.use(http.post(api("/api/videos/generate"), () => (++calls <= 3 ? HttpResponse.error() : HttpResponse.json(made, { status: 202 }))))
  const requests = captureRequests()
  const start = openWindow()
  const ask = { model: "m", prompt: "A cat", aspect: "9:16", durationS: 6, resolution: "480p", sound: true, startFrame: null, endFrame: null, target: { kind: "library" } }
  await start(ask)
  await start(ask)
  const bodies = (await requests.matching(/\/api\/videos\/generate$/)).map((request) => request.jsonBody as { idempotency_key: string })
  expect(bodies).toHaveLength(4)
  expect(new Set(bodies.map((body) => body.idempotency_key)).size).toBe(1)
})
