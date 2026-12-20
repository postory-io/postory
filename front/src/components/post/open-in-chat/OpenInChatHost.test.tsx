/** Open in chat: no chat holds the post → Home with it; else the choice of its chats or a new one. */
import { beforeEach, expect, it, vi } from "vitest"

const push = vi.fn()
vi.mock("next/navigation", async (importOriginal) => ({
  ...(await importOriginal<typeof import("next/navigation")>()), useRouter: () => ({ push }),
}))
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/services/attachedPosts", () => ({ getAttachedPost: vi.fn(), listPostChats: vi.fn(), resolvePostLink: vi.fn() }))

import { SESSION_BASE, START_PATH } from "@/components/studio/agentRoutes"
import { openPostInChat, takePostHandoff } from "@/lib/openPostInChat"
import { getAttachedPost, listPostChats } from "@/services/attachedPosts"
import { act, fireEvent, renderWithProviders as render, screen } from "@/test/render"
import type { AttachedPost } from "@/types/attachedPost"
import { OpenInChatHost } from "./OpenInChatHost"

const post: AttachedPost = { id: "p1", status: "draft", text: "Hello", media_url: null, media_type: null, attachable: true }
beforeEach(() => {
  vi.clearAllMocks()
  sessionStorage.clear()
  vi.mocked(getAttachedPost).mockResolvedValue(post)
  vi.mocked(listPostChats).mockResolvedValue([])
})
const press = async (request: Parameters<typeof openPostInChat>[0]) => {
  render(<OpenInChatHost />)
  await act(async () => { openPostInChat(request) })
}

it("no chat holds it: Home with the post and the ask", async () => {
  await press({ postId: "p1", source: "assistant", ask: "draw an image" })
  expect(push).toHaveBeenCalledWith(START_PATH)
  expect(takePostHandoff("home")).toEqual({ post, ask: "draw an image" })
  expect(screen.queryByTestId("open-in-chat-dialog")).toBeNull()
})

it("chats hold it: every one is offered, and a new chat", async () => {
  vi.mocked(listPostChats).mockResolvedValue([
    { id: "c2", name: "Launch", updated_at: new Date().toISOString() }, { id: "c1", name: null, updated_at: new Date().toISOString() },
  ])
  await press({ postId: "p1", source: "list_menu" })
  expect(push).not.toHaveBeenCalled()
  const rows = screen.getAllByTestId("open-in-chat-existing")
  expect(rows.map((row) => row.textContent)).toEqual([expect.stringContaining("Launch"), expect.stringContaining("Untitled chat")])
  fireEvent.click(rows[0])
  expect(push).toHaveBeenCalledWith(`${SESSION_BASE}/c2`)
  expect(takePostHandoff("home")).toBeNull()
  expect(takePostHandoff("c2")?.post?.id).toBe("p1")
})

it("New chat goes to Home", async () => {
  vi.mocked(listPostChats).mockResolvedValue([{ id: "c2", name: "Launch", updated_at: new Date().toISOString() }])
  await press({ postId: "p1", source: "calendar_menu" })
  fireEvent.click(screen.getByTestId("open-in-chat-new"))
  expect(push).toHaveBeenCalledWith(START_PATH)
})

it("from a chat's own window: that chat, no choice", async () => {
  await press({ postId: "p1", source: "post_window", sessionId: "c9" })
  expect(listPostChats).not.toHaveBeenCalled()
  expect(takePostHandoff("c9")?.post?.id).toBe("p1")
})

it("an ask with no saved post goes alone", async () => {
  await press({ postId: null, source: "assistant", ask: "write about cats" })
  expect(getAttachedPost).not.toHaveBeenCalled()
  expect(takePostHandoff("home")).toEqual({ post: null, ask: "write about cats" })
})

it("a post already out opens nothing", async () => {
  vi.mocked(getAttachedPost).mockResolvedValue({ ...post, status: "archived", attachable: false })
  await press({ postId: "p1", source: "list_menu" })
  expect(push).not.toHaveBeenCalled()
})
