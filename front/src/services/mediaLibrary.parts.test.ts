/** The resumable upload's part loop: three parts at once, retry with backoff, fresh URLs on a 403, cancel. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import type { PresignedPutParams } from "@/lib/presignedPut"

interface Put { params: PresignedPutParams; ok: () => void; fail: (status: number) => void }
const calls = vi.hoisted(() => ({ puts: [] as Put[], reads: 0, urls: [] as Array<Record<string, string>>, received: [] as number[][] }))
const report = vi.hoisted(() => vi.fn())

vi.mock("@/lib/presignedPut", () => ({
  presignedPut: (params: PresignedPutParams) => new Promise<void>((resolve, reject) => {
    if (params.signal?.aborted) return reject(new DOMException("Upload cancelled", "AbortError"))
    params.signal?.addEventListener("abort", () => reject(new DOMException("Upload cancelled", "AbortError")), { once: true })
    calls.puts.push({
      params,
      ok: () => { params.onProgress?.(100); resolve() },
      fail: (status) => { const error = new Error(`Upload failed with status ${status}`); params.onError?.(error, status); reject(error) },
    })
  }),
}))
vi.mock("./api", () => ({
  apiRequest: vi.fn(async () => {
    const read = calls.reads++
    return { part_size: 10, received: calls.received[read] ?? [], upload_urls: calls.urls[read] ?? calls.urls[0] }
  }),
}))
vi.mock("./mediaUploadTelemetry", () => ({ reportR2UploadFailure: report }))

import { PART_CONCURRENCY, PART_TRIES, sendUploadParts } from "./mediaLibrary"

const file = new File(["x".repeat(45)], "clip.mp4", { type: "video/mp4" })
const urls = (tag: string) => Object.fromEntries([1, 2, 3, 4, 5].map((n) => [String(n), `https://r2.test/${tag}/${n}`]))
const flush = () => vi.advanceTimersByTimeAsync(0)
const open = () => calls.puts.filter((put) => !("done" in put))
function settle(put: Put, how: "ok" | number) {
  Object.assign(put, { done: true })
  if (how === "ok") put.ok()
  else put.fail(how)
}

beforeEach(() => {
  vi.useFakeTimers()
  calls.puts = []
  calls.reads = 0
  calls.urls = [urls("first")]
  calls.received = []
  report.mockClear()
})
afterEach(() => { vi.useRealTimers() })

describe("sendUploadParts", () => {
  it("sends three parts at once, retries a failed part after a pause, and its progress only grows", async () => {
    const seen: number[] = []
    const done = sendUploadParts("a1", file, (percent) => seen.push(percent))
    await flush()
    expect(open().map((put) => put.params.url)).toEqual(["https://r2.test/first/1", "https://r2.test/first/2", "https://r2.test/first/3"])
    expect(PART_CONCURRENCY).toBe(3)
    open()[0].params.onProgress?.(50)
    settle(open()[0], 0)  // a network blip
    await flush()
    expect(open()).toHaveLength(2)  // the failed part waits out its backoff
    await vi.advanceTimersByTimeAsync(1000)
    expect(open().map((put) => put.params.url)).toContain("https://r2.test/first/1")
    while (open().length) {
      for (const put of open()) settle(put, "ok")
      await flush()
    }
    await done
    expect(calls.reads).toBe(1)
    expect(seen.at(-1)).toBe(100)
    expect(seen).toEqual([...seen].sort((a, b) => a - b))
    expect(new Set(seen).size).toBe(seen.length)
    expect(report).not.toHaveBeenCalled()
  })

  it("an expired URL (403) re-reads the parts and sends that part on its fresh URL; a part already stored counts as sent", async () => {
    calls.urls = [urls("first"), urls("fresh")]
    calls.received = [[], [2]]
    const done = sendUploadParts("a1", file)
    await flush()
    settle(open()[0], 403)
    settle(open()[0], 403)
    await vi.advanceTimersByTimeAsync(1000)
    expect(calls.reads).toBe(2)
    expect(open().map((put) => put.params.url)).toEqual(["https://r2.test/first/3", "https://r2.test/fresh/1", "https://r2.test/fresh/4"])
    while (open().length) {
      for (const put of open()) settle(put, "ok")
      await flush()
    }
    await done
    expect(calls.puts.map((put) => put.params.url).filter((url) => url.endsWith("/2"))).toEqual(["https://r2.test/first/2"])
  })

  it("a part that fails every try fails the upload once, reported once, and stops the parts beside it", async () => {
    const done = sendUploadParts("a1", file)
    const failed = expect(done).rejects.toThrow("Upload failed with status 500")
    await flush()
    const siblings = open().slice(1)
    for (let attempt = 1; attempt <= PART_TRIES; attempt++) {
      settle(open().find((put) => put.params.url.endsWith("/1"))!, 500)
      await vi.advanceTimersByTimeAsync(1000 * 2 ** (attempt - 1))
    }
    await failed
    expect(report).toHaveBeenCalledTimes(1)
    expect(report.mock.calls[0][1]).toMatchObject({ http_status: 500, part: 1, tries: PART_TRIES })
    expect(siblings.every((put) => put.params.signal?.aborted)).toBe(true)
  })

  it("cancel aborts every part in flight and sends nothing more", async () => {
    const cancel = new AbortController()
    const done = sendUploadParts("a1", file, undefined, cancel.signal)
    const rejected = expect(done).rejects.toMatchObject({ name: "AbortError" })
    await flush()
    const inFlight = open()
    cancel.abort()
    await rejected
    expect(inFlight.every((put) => put.params.signal?.aborted)).toBe(true)
    await vi.advanceTimersByTimeAsync(10_000)
    expect(calls.puts).toHaveLength(3)
    expect(report).not.toHaveBeenCalled()
  })
})
