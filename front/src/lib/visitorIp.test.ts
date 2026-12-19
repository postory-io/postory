import { beforeEach, describe, expect, it, vi } from "vitest"

// The SSR reads of /r/<token> and /p/<token> carry the
// visitor's IP (nginx's X-Real-IP), so the API's per-IP limit is per visitor.
const incoming = new Headers()
vi.mock("next/headers", () => ({ headers: async () => incoming }))
const serverApiFetch = vi.fn()
vi.mock("@/lib/serverApiFetch", () => ({ serverApiFetch: (...a: unknown[]) => serverApiFetch(...a) }))
vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("NEXT_NOT_FOUND")
  },
}))

import { visitorIpHeaders } from "./visitorIp"
import ClientReviewPage from "@/app/[lang]/r/[token]/page"
import SharedPostPage from "@/app/[lang]/p/[token]/page"

beforeEach(() => {
  for (const k of [...incoming.keys()]) incoming.delete(k)
  serverApiFetch.mockReset()
  serverApiFetch.mockResolvedValue(new Response(null, { status: 404 }))
})

describe("visitorIpHeaders", () => {
  it("forwards nginx's X-Real-IP", async () => {
    incoming.set("x-real-ip", "203.0.113.7")
    expect(await visitorIpHeaders()).toEqual({ "X-Real-IP": "203.0.113.7" })
  })

  it("forwards nothing without one", async () => {
    expect(await visitorIpHeaders()).toEqual({})
  })
})

describe.each([
  ["/r/[token]", ClientReviewPage, "/api/public/review/tok-r"],
  ["/p/[token]", SharedPostPage, "/api/public/share/tok-p"],
])("%s SSR fetch", (_route, Page, path) => {
  it("carries the visitor's IP to the API", async () => {
    incoming.set("x-real-ip", "198.51.100.23")
    const token = path.split("/").pop() as string
    await expect(Page({ params: Promise.resolve({ token }) })).rejects.toThrow("NEXT_NOT_FOUND")
    expect(serverApiFetch).toHaveBeenCalledTimes(1)
    const [url, init] = serverApiFetch.mock.calls[0]
    expect(url).toContain(path)
    expect(init).toMatchObject({ cache: "no-store", headers: { "X-Real-IP": "198.51.100.23" } })
  })
})
