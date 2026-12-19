import { act, renderHook } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import type { AiImageGeneration } from "@/services/aiImages"

vi.mock("@/services/aiImages", () => ({
  generateAiImage: vi.fn(),
  getAiImageGeneration: vi.fn(),
  getAiImageModels: vi.fn(() => new Promise(() => {})),
}))
vi.mock("@/lib/reportClientError", () => ({ reportClientError: vi.fn() }))

import { generateAiImage, getAiImageGeneration } from "@/services/aiImages"

import { useAiImageGeneration } from "./useAiImageGeneration"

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

describe("useAiImageGeneration", () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })
  afterEach(() => {
    vi.useRealTimers()
  })

  it("calls an outcome unknown, not failed, when status checks fail past the wait — and a recheck settles it", async () => {
    vi.mocked(generateAiImage).mockResolvedValue(generation())
    vi.mocked(getAiImageGeneration).mockRejectedValue(new Error("offline"))
    const { result } = renderHook(() => useAiImageGeneration(false))

    await act(async () => {
      await result.current.start({ postId: "p1", prompt: "a lime", model: "m", aspect: "1:1" })
    })
    expect(result.current.phase.kind).toBe("working")

    await act(async () => {
      await vi.advanceTimersByTimeAsync(6 * 60 * 1000 + 5000)
    })
    // The server may have made and charged the image: no "nothing was charged" failure.
    expect(result.current.phase).toEqual({ kind: "unknown", id: "g1" })

    vi.mocked(getAiImageGeneration).mockResolvedValue(generation({ status: "succeeded", credits_charged: 14 }))
    act(() => result.current.recheck("g1"))
    expect(result.current.phase.kind).toBe("working")
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2500)
    })
    expect(result.current.phase.kind).toBe("done")
    expect(generateAiImage).toHaveBeenCalledTimes(1)
  })

  it("follows each take of a start by its id: a failed one leaves the others, the set is done once any was made", async () => {
    vi.mocked(generateAiImage).mockResolvedValue(generation({ variant_ids: ["g1", "g2", "g3"] }))
    vi.mocked(getAiImageGeneration).mockImplementation(async (id) => (id === "g2"
      ? generation({ id, status: "failed", error_code: "refused_by_provider" })
      : generation({ id, status: "succeeded", credits_charged: 14 })))
    const { result } = renderHook(() => useAiImageGeneration(false))

    await act(async () => {
      await result.current.start({ postId: "p1", prompt: "a lime", model: "m", aspect: "1:1", variants: 3 })
    })
    expect(vi.mocked(generateAiImage).mock.calls.at(-1)?.[0]).toMatchObject({ variants: 3 })
    expect(result.current.takes.map((take) => [take.id, take.phase.kind])).toEqual([["g1", "working"], ["g2", "working"], ["g3", "working"]])
    expect(result.current.phase.kind).toBe("working")

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2500)
    })
    expect(result.current.takes.map((take) => take.phase.kind)).toEqual(["done", "failed", "done"])
    expect(result.current.phase).toMatchObject({ kind: "done", generation: { id: "g1" } })
    expect(vi.mocked(getAiImageGeneration).mock.calls.map(([id]) => id).sort()).toEqual(["g1", "g2", "g3"])
  })

  it("rechecks every take whose outcome is unknown, never starting another", async () => {
    vi.mocked(generateAiImage).mockClear()
    vi.mocked(generateAiImage).mockResolvedValue(generation({ variant_ids: ["g1", "g2"] }))
    vi.mocked(getAiImageGeneration).mockRejectedValue(new Error("offline"))
    const { result } = renderHook(() => useAiImageGeneration(false))
    await act(async () => {
      await result.current.start({ postId: "p1", prompt: "a lime", model: "m", aspect: "1:1", variants: 2 })
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(6 * 60 * 1000 + 5000)
    })
    expect(result.current.takes.map((take) => take.phase.kind)).toEqual(["unknown", "unknown"])
    expect(result.current.phase).toEqual({ kind: "unknown", id: "g1" })

    vi.mocked(getAiImageGeneration).mockImplementation(async (id) => generation({ id, status: "succeeded", credits_charged: 14 }))
    act(() => result.current.recheck("g1"))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2500)
    })
    expect(result.current.takes.map((take) => take.phase.kind)).toEqual(["done", "done"])
    expect(generateAiImage).toHaveBeenCalledTimes(1)
  })
})
