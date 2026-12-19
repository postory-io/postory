/** "Edit with AI" on a Studio card's image and its "Generate image": each hands the
 * ask to the chat composer for that post — the edit with that image — and opens no dialog of its own. */
import { screen, waitFor } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { getPostMedia } from "@/services/media"
import { renderWith } from "@/test/render/providers"
import { userEvent } from "@/test/render"
import type { SessionPost } from "@/types/session"
import { ChatImageActionsProvider } from "@/components/chat/imageMode/ChatImageActionsContext"
import { SessionPostCard } from "./SessionPostCard"

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/services/sessions", () => ({ updateSessionPost: vi.fn() }))
vi.mock("@/services/scheduled-posts", () => ({ listScheduledPosts: vi.fn(async () => ({ scheduledPosts: [] })) }))
vi.mock("@/services/posts", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/posts")>(),
  createSessionShadow: vi.fn(),
  getPost: vi.fn(async (id: string) => ({ id, content: "Part one", media: [], segments: [] })),
}))
vi.mock("@/services/media", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/media")>(),
  getPostMedia: vi.fn(async () => []),
}))
vi.setConfig({ testTimeout: 30_000 })

const wireMedia = (id: string, position: number) => ({
  id, public_url: `https://cdn.test/${id}.jpg`, media_type: "image", mime_type: "image/jpeg", file_size: 1000,
  file_name: `${id}.jpg`, status: "uploaded", position, uploaded_at: "2026-11-17T10:00:00Z", expires_at: null, alt_text: null,
})

const post = {
  id: "post-one", post: "A post about tea", parts: null, isThread: false,
  model: null, dbPostId: "shadow-1", perConnectionSettings: {},
} as SessionPost

beforeEach(() => {
  vi.clearAllMocks()
  const css = (globalThis as unknown as { CSS?: { supports?: () => boolean } }).CSS ?? {}
  css.supports ??= () => false
  ;(globalThis as { CSS?: unknown }).CSS = css
})

function renderCard(card: SessionPost, forPost = vi.fn()) {
  renderWith(
    <ChatImageActionsProvider value={{ forPost }}>
      <SessionPostCard post={card} sessionId="studio-session" onRegenerate={vi.fn()} />
    </ChatImageActionsProvider>,
    { auth: true, referenceData: true },
  )
  return forPost
}

describe("Edit with AI and Generate image on a chat's card", () => {
  it("Edit with AI hands this post's image to the chat composer", async () => {
    vi.mocked(getPostMedia).mockResolvedValue([wireMedia("m0", 0), wireMedia("m1", 1)] as never)
    const forPost = renderCard(post)
    const user = userEvent.setup()

    await waitFor(() => expect(screen.getAllByTestId("media-edit-with-ai")).toHaveLength(2))
    await user.click(screen.getAllByTestId("media-edit-with-ai")[0])
    expect(forPost).toHaveBeenCalledWith("post-one", expect.objectContaining({ id: "m0", publicUrl: "https://cdn.test/m0.jpg" }))
    // The card opens no dialog of its own: the chat's composer does the edit.
    expect(screen.queryByTestId("ai-image-dialog")).toBeNull()
  })

  it("Generate image hands this post to the chat composer, with no photo", async () => {
    vi.mocked(getPostMedia).mockResolvedValue([] as never)
    const forPost = renderCard(post)
    const user = userEvent.setup()
    // It is the card's Add media ▾ menu's "Generate with AI…".
    await user.click(await screen.findByTestId("composer-media-menu"))
    await user.click(await screen.findByTestId("composer-ai-image"))
    expect(forPost).toHaveBeenCalledWith("post-one")
    expect(screen.queryByTestId("ai-image-dialog")).toBeNull()
  })

  it("a full post's Generate with AI is greyed out, saying why", async () => {
    // A Bluesky post takes 4 images.
    vi.mocked(getPostMedia).mockResolvedValue([0, 1, 2, 3].map((i) => wireMedia(`m${i}`, i)) as never)
    const forPost = renderCard({ ...post, contentPlatform: "bluesky" } as SessionPost)
    const user = userEvent.setup()
    await waitFor(() => expect(screen.getAllByTestId("media-edit-with-ai")).toHaveLength(4))
    await user.click(await screen.findByTestId("composer-media-menu"))
    const item = await screen.findByTestId("composer-ai-image")
    expect(item).toHaveAttribute("data-disabled")
    await user.hover(screen.getByTestId("composer-ai-image-wrap"))
    expect((await screen.findAllByText("This post is full (4 max). Remove one first.")).length).toBeGreaterThan(0)
    expect(forPost).not.toHaveBeenCalled()
  })

  it("is not offered on a thread's card", async () => {
    vi.mocked(getPostMedia).mockResolvedValue([wireMedia("m0", 0)] as never)
    renderCard({ ...post, parts: ["One", "Two"], isThread: true } as SessionPost)
    await waitFor(() => expect(getPostMedia).toHaveBeenCalled())
    expect(screen.queryByTestId("media-edit-with-ai")).toBeNull()
  })

  it("a read-only view (no composer to hand to) offers neither", async () => {
    vi.mocked(getPostMedia).mockResolvedValue([wireMedia("m0", 0)] as never)
    renderWith(<SessionPostCard post={post} sessionId="studio-session" onRegenerate={vi.fn()} />, { auth: true, referenceData: true })
    await waitFor(() => expect(getPostMedia).toHaveBeenCalled())
    await screen.findAllByTestId("media-image")
    expect(screen.queryByTestId("media-edit-with-ai")).toBeNull()
    expect(screen.queryByTestId("composer-ai-image")).toBeNull()
  })

  // While the agent's turn runs Edit with AI stays on the image, greyed, never hidden.
  it("greys Edit with AI out while the agent's turn runs", async () => {
    vi.mocked(getPostMedia).mockResolvedValue([wireMedia("m0", 0)] as never)
    const forPost = vi.fn()
    renderWith(
      <ChatImageActionsProvider value={{ forPost }}>
        <SessionPostCard post={post} sessionId="studio-session" onRegenerate={vi.fn()} isProcessing />
      </ChatImageActionsProvider>,
      { auth: true, referenceData: true },
    )
    const badge = await screen.findByTestId("media-edit-with-ai")
    expect(badge).toBeDisabled()
    expect(screen.getByTestId("composer-media-menu")).toBeDisabled()
  })
})
