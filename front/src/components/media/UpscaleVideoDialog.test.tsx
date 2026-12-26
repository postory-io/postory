/** Recreate in 1080p: a start whose answer was lost may be running and paid for, so pressed again it is the same start. */
import { http, HttpResponse } from "msw"
import { beforeEach, expect, it, vi } from "vitest"

import type { AiVideoGeneration } from "@/services/aiVideos"
import { api } from "@/test/msw/base"
import { captureRequests } from "@/test/msw/record"
import { server } from "@/test/msw/server"
import { renderWithProviders, screen, userEvent, waitFor } from "@/test/render"

import { UpscaleVideoDialog } from "./UpscaleVideoDialog"
import { resetAiVideoModelsCache } from "./useAiVideoGeneration"

vi.mock("@/lib/reportClientError", async (original) => ({ ...(await original<object>()), reportClientError: vi.fn() }))

const upscaler = (key: string) => ({
  key, label: key, summary: "", price_credits: 10, expected_seconds: 60, max_seconds: 180, part_seconds: 30, parts: 1,
  width: 1080, height: 1920, refusal: null,
})
/** What each press of Start is answered with, in order. */
let answers: (() => Response)[]
const lost = () => HttpResponse.json({ detail: "Bad gateway" }, { status: 502 })
const refused = (status: number, code: string) => () => HttpResponse.json({ detail: "Refused", code }, { status })
const queued = () => HttpResponse.json({ id: "u1", status: "queued" } as AiVideoGeneration, { status: 202 })

beforeEach(() => {
  resetAiVideoModelsCache()
  server.use(
    http.get(api("/api/videos/models"), () => HttpResponse.json({ models: [], upscalers: [], changers: [] })),
    http.post(api("/api/videos/upscale/options"), () => HttpResponse.json({
      video: { kind: "library", id: "v1", seconds: 6, width: 480, height: 854, resolution: "480p" },
      needs_upscale: true, upscalers: [upscaler("one"), upscaler("two")], default: "one",
    })),
    http.post(api("/api/videos/upscale"), () => (answers.shift() ?? queued)()),
  )
})

function open() {
  const onStarted = vi.fn()
  const requests = captureRequests()
  renderWithProviders(<UpscaleVideoDialog open onOpenChange={vi.fn()} video={{ kind: "library", id: "v1" }} onStarted={onStarted} />)
  const user = userEvent.setup()
  const sent = async () => (await requests.matching(/\/api\/videos\/upscale$/)).map((r) => r.jsonBody as { idempotency_key: string; upscaler: string })
  const press = async () => {
    const before = (await sent()).length
    await waitFor(() => expect(screen.getByTestId("upscale-start")).toBeEnabled())
    await user.click(screen.getByTestId("upscale-start"))
    await waitFor(async () => expect(await sent()).toHaveLength(before + 1))
    await waitFor(() => expect(screen.getByTestId("upscale-start")).toBeEnabled())
  }
  return { onStarted, sent, press, user }
}

it("presses again with the lost start's key, past the hourly limit too, and never says nothing was charged", async () => {
  answers = [lost, refused(429, "rate_limited"), queued]
  const { onStarted, sent, press } = open()
  await press()
  expect(await screen.findByTestId("upscale-refusal")).toHaveTextContent("Something went wrong. Try again.")
  expect(screen.getByTestId("upscale-refusal")).not.toHaveTextContent("Nothing was charged")
  await press()
  await press()
  await waitFor(() => expect(onStarted).toHaveBeenCalledWith(expect.objectContaining({ id: "u1" })))
  expect(new Set((await sent()).map((body) => body.idempotency_key)).size).toBe(1)
})

it("starts another upscaler, and any one after a refusal, under a new key", async () => {
  answers = [lost, refused(422, "reference_unavailable"), queued]
  const { sent, press, user } = open()
  await press()
  await user.click(screen.getByTestId("upscale-option-two"))
  await press()
  await press()
  const bodies = await sent()
  expect(bodies.map((body) => body.upscaler)).toEqual(["one", "two", "two"])
  expect(new Set(bodies.map((body) => body.idempotency_key)).size).toBe(3)
})
