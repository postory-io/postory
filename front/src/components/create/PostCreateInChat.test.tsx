/**
 * The post editor's Create image: the chat opens in a new tab and the post stays; what that chat
 * makes comes back under the post with "Add to post", which puts it on the post (or the part) the window came from.
 */
import { fireEvent, screen, waitFor } from "@testing-library/react"
import { http, HttpResponse } from "msw"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { resetAiImageModelsCache } from "@/components/media/useAiImageModels"
import { makeUser } from "@/test/factories/user"
import { api } from "@/test/msw/base"
import { captureRequests } from "@/test/msw/record"
import { server } from "@/test/msw/server"
import { renderWith } from "@/test/render/providers"

import { CreateInChatButton, PostChatResults, PostCreateInChatProvider } from "./PostCreateInChat"

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.setConfig({ testTimeout: 30_000 })

const MODELS = {
  models: [{ id: "google/gemini-nano-banana-3", label: "Nano Banana 3", price_credits: 14, price_credits_with_photos: 16, max_references: 3, match_aspects: ["1:1"] }],
  default_model: "google/gemini-nano-banana-3", aspects: ["1:1", "4:5", "16:9"], match_aspects: ["1:1"], prompt_max: 2000,
}

const MADE = {
  id: "asset-made", file_name: "lime.png", url: "https://cdn.test/lime.png", media_type: "image", source: "ai",
  folder_id: null, size_bytes: 10, width: 1024, height: 1024, duration_seconds: null, created_at: "2026-12-09T10:00:00Z",
}

describe("the post editor's Create image", () => {
  beforeEach(() => {
    sessionStorage.clear()
    localStorage.clear()
    server.use(
      http.get(api("/api/images/models"), () => HttpResponse.json(MODELS)),
      http.get(api("/api/videos/models"), () => HttpResponse.json({ default_aspect: "9:16", default_model: "x", models: [], prompt_max: 2000, ui_durations: [] })),
      http.get(api("/api/accounts"), () => HttpResponse.json({ connectors: [] })),
      http.get(api("/api/sessions/active-task"), () => HttpResponse.json({ sessions: [], limit: 3 })),
      http.post(api("/api/sessions"), () => HttpResponse.json({ id: "sess-post" })),
      http.get(api("/api/media-library"), ({ request }) => {
        const sessionId = new URL(request.url).searchParams.get("session_id")
        return HttpResponse.json({ items: sessionId === "sess-post" ? [MADE] : [], total: sessionId === "sess-post" ? 1 : 0, next_cursor: null })
      }),
    )
  })
  afterEach(() => {
    resetAiImageModelsCache()
    vi.restoreAllMocks()
  })

  it("starts a chat in a new tab and offers what it made back to the post", async () => {
    vi.spyOn(window, "open").mockReturnValue({ location: { href: "" }, close: vi.fn() } as unknown as Window)
    const attach = vi.fn(async () => {})
    renderWith(
      <PostCreateInChatProvider>
        <CreateInChatButton kind="image" label="AI image" text={() => "Spring sale"} media={() => []} attach={attach} />
        <PostChatResults />
      </PostCreateInChatProvider>,
      { auth: { user: makeUser() }, referenceData: true },
    )
    const requests = captureRequests()
    fireEvent.click(screen.getByTestId("composer-create-image"))
    fireEvent.change(await screen.findByTestId("chat-composer"), { target: { value: "An image for it" } })
    fireEvent.click(await screen.findByTestId("chat-send"))

    // The window closes; the post shows the chat and, once read, its file.
    await waitFor(() => expect(screen.queryByTestId("create-in-chat")).toBeNull())
    expect(await screen.findByTestId("post-chat-run-open")).toHaveAttribute("href", "/studio/sess-post")
    const [list] = await requests.matching(/\/api\/media-library/)
    expect(new URL(list.url).searchParams.get("session_id")).toBe("sess-post")
    fireEvent.click(await screen.findByTestId("post-chat-file-add"))
    await waitFor(() => expect(attach).toHaveBeenCalledWith(expect.objectContaining({ id: "asset-made" })))
    expect(await screen.findByText("Added")).toBeInTheDocument()
  })
})
