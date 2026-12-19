import { afterEach, describe, expect, it } from "vitest"
import { http, HttpResponse } from "msw"

import { setNetworksCatalog } from "@/lib/networkLimits"
import { networksCatalog } from "@/test/factories/networks"
import { api } from "@/test/msw/base"
import { captureRequests } from "@/test/msw/record"
import { server } from "@/test/msw/server"
import { renderWithProviders, screen, userEvent, waitFor } from "@/test/render"

import { altLimits, AltTextEditor } from "./AltTextEditor"

/** The registry with the alt limits the backend declares (X 1000, Bluesky 2000, Threads 1000). */
function catalogWithAlt() {
  const catalog = networksCatalog()
  const limits: Record<string, number> = { x: 1000, bluesky: 2000, threads: 1000 }
  for (const network of catalog.networks) {
    network.media = { ...network.media, alt_text_max: limits[network.platform] ?? null }
  }
  return catalog
}

afterEach(() => setNetworksCatalog(networksCatalog()))

describe("altLimits", () => {
  it("lists each selected network's limit, capped at what is stored, and skips one with no alt", () => {
    const catalog = catalogWithAlt()
    expect(altLimits(catalog, ["bluesky", "x", "linkedin"])).toEqual([
      { platform: "bluesky", label: "Bluesky", limit: 1000 },
      { platform: "x", label: "X", limit: 1000 },
    ])
    expect(altLimits(null, ["x"])).toEqual([])
  })
})

describe("AltTextEditor", () => {
  it("counts against the tightest network and saves the trimmed text", async () => {
    setNetworksCatalog(catalogWithAlt())
    const requests = captureRequests()
    server.use(
      http.patch(api("/api/posts/p1/media/m1"), async ({ request }) => {
        const body = (await request.json()) as { alt_text: string | null }
        return HttpResponse.json({ id: "m1", alt_text: body.alt_text })
      }),
    )
    const user = userEvent.setup()
    renderWithProviders(<AltTextEditor postId="p1" mediaId="m1" platforms={["x", "bluesky"]} />)

    expect(screen.getByTestId("alt-text-count")).toHaveTextContent(/^0 \/ 1000$/)
    const save = screen.getByRole("button", { name: "Save alt text" })
    expect(save).toBeDisabled()

    await user.type(screen.getByLabelText("Alt text"), "  A dog on a beach ")
    expect(screen.getByTestId("alt-text-count")).toHaveTextContent(/^16 \/ 1000$/)
    await user.click(save)

    const [req] = await requests.matching("/api/posts/p1/media/m1")
    expect(req.jsonBody).toEqual({ alt_text: "A dog on a beach" })
    await waitFor(() => expect(screen.getByRole("button", { name: "Saved" })).toBeDisabled())
  })

  it("refuses to save over the limit and marks it", async () => {
    setNetworksCatalog(catalogWithAlt())
    const user = userEvent.setup()
    renderWithProviders(<AltTextEditor postId="p1" mediaId="m1" platforms={["threads"]} initialAlt="short" />)

    const field = screen.getByLabelText("Alt text")
    await user.clear(field)
    await user.click(field)
    await user.paste("a".repeat(1001))
    expect(screen.getByTestId("alt-text-count")).toHaveTextContent(/^1001 \/ 1000$/)
    expect(field).toHaveAttribute("aria-invalid", "true")
    expect(screen.getByRole("button", { name: "Save alt text" })).toBeDisabled()
  })

  it("clears the alt with null", async () => {
    const requests = captureRequests()
    server.use(
      http.patch(api("/api/posts/p1/media/m1"), () => HttpResponse.json({ id: "m1", alt_text: null })),
    )
    const user = userEvent.setup()
    renderWithProviders(<AltTextEditor postId="p1" mediaId="m1" platforms={["x"]} initialAlt="Old text" />)

    await user.clear(screen.getByLabelText("Alt text"))
    await user.click(screen.getByRole("button", { name: "Save alt text" }))

    const [req] = await requests.matching("/api/posts/p1/media/m1")
    expect(req.jsonBody).toEqual({ alt_text: null })
  })
})
