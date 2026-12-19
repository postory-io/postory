import { describe, expect, it, vi } from "vitest"
import { http, HttpResponse } from "msw"

import { makeUser } from "@/test/factories/user"
import { api } from "@/test/msw/base"
import { captureRequests } from "@/test/msw/record"
import { server } from "@/test/msw/server"
import { screen, userEvent, waitFor } from "@/test/render"
import { renderWith } from "@/test/render/providers"
import type { AiImageModels } from "@/services/aiImages"

import { AiImageDialog, type AiImageDialogProps } from "./AiImageDialog"

vi.mock("@/lib/analytics", () => ({ default: { capture: vi.fn() } }))

const MODELS: AiImageModels = {
  models: [{ id: "openai/gpt-image-2.6-flare", label: "GPT Image 2.6", price_credits: 60, price_credits_with_photos: 84,
    max_references: 3, match_aspects: ["1:1"], resolutions: [], default_resolution: "1K" }],
  default_model: "openai/gpt-image-2.6-flare", aspects: ["1:1"], match_aspects: ["1:1"], prompt_max: 2000,
}
const image = (id: string) => ({ asset_id: id, url: `https://cdn.test/${id}.jpg`, width: 400, height: 400, alt_text: "Brand photo", available: true })
const item = (ids = ["a1"]) => ({ id: "b1", name: "Product template", slug: "product", category: "prop", text: "A product on a blue table", images: ids.map(image),
  order: 0, last_used_at: null, created_at: "2026-12-01T08:00:00Z", updated_at: "2026-12-01T08:00:00Z" })

function mount(props: Partial<AiImageDialogProps> = {}) {
  server.use(http.get(api("/api/images/models"), () => HttpResponse.json(MODELS)))
  return renderWith(<AiImageDialog open onOpenChange={vi.fn()} ensurePostId={async () => "p1"} onGenerated={vi.fn()} {...props} />,
    { auth: { user: makeUser({ is_email_verified: true }) } })
}
function kit(ids = ["a1"]) {
  server.use(http.get(api("/api/elements"), () => HttpResponse.json({ items: [item(ids)], limit: 100 })))
}

describe("image prompt Elements", () => {

  it("offers the same variables when typed and counts own copies only once", async () => {
    kit(["a1", "a2", "a3"])
    mount({ prefill: { photos: [{ ref: { kind: "post_media", id: "m0" }, url: "https://cdn.test/a1.jpg", assetId: "a1" }] } })
    const user = userEvent.setup()
    await user.type(await screen.findByTestId("ai-image-prompt"), "@pro")
    await user.click(await screen.findByRole("option", { name: /Product template/ }))
    expect(screen.getByTestId("ai-image-prompt")).toHaveValue("@product ")
    expect(screen.getAllByTestId("ai-image-element-photo")).toHaveLength(2)
    expect(screen.getByTestId("ai-image-add-photo")).toBeDisabled()
    expect(screen.getByTestId("ai-image-generate")).toBeEnabled()
    expect(screen.queryByTestId("ai-image-element-status")).not.toBeInTheDocument()
  })

  it("refuses an over-limit selection rather than dropping photos", async () => {
    kit(["a1", "a2", "a3"])
    mount({ prefill: { prompt: "@product", photos: [{ ref: { kind: "post_media", id: "m0" }, url: "https://cdn.test/other.jpg" }] } })
    expect(await screen.findByTestId("ai-image-element-status")).toHaveTextContent(/Loading|4 photos selected/)
    await waitFor(() => expect(screen.getByTestId("ai-image-element-status")).toHaveTextContent("4 photos selected. This model allows 3."))
    expect(screen.getAllByTestId("ai-image-element-photo")).toHaveLength(3)
    expect(screen.getByTestId("ai-image-generate")).toBeDisabled()
  })


})
