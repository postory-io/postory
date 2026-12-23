/** A video start whose answer was lost may be running and paid for: asked again, it is the same start. */
import { act, renderHook } from "@testing-library/react"
import { expect, it, vi } from "vitest"

import { generateAiVideo } from "@/services/aiVideos"

import { useAiVideoGeneration } from "./useAiVideoGeneration"

vi.mock("@/services/aiVideos", async (original) => ({ ...(await original<object>()), generateAiVideo: vi.fn() }))
vi.mock("@/lib/reportClientError", async (original) => ({ ...(await original<object>()), reportClientError: vi.fn() }))

it("sends the key of the lost start again for the same ask, a new one for another", async () => {
  vi.mocked(generateAiVideo).mockRejectedValue(new TypeError("Failed to fetch"))
  const { result } = renderHook(() => useAiVideoGeneration(true))
  const start = (prompt: string) => act(async () => { await result.current.start({ prompt } as never) })
  await start("A cat")
  await start("A cat")
  await start("A dog")
  const keys = vi.mocked(generateAiVideo).mock.calls.map(([input]) => input.idempotencyKey)
  expect(keys[1]).toBe(keys[0])
  expect(keys[2]).not.toBe(keys[0])
})
