/**
 * "From this chat" in a thread part's media menu puts the photo on that part — with what is typed and
 * unsaved in the other parts kept (saved first, the editor never rebuilt), and shut on a part not written yet.
 */
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest"

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/services/sessions", () => ({ updateSessionPost: vi.fn() }))
vi.mock("@/services/scheduled-posts", () => ({ listScheduledPosts: vi.fn(async () => ({ scheduledPosts: [] })) }))
vi.mock("@/services/chatPhotoAttach", () => ({ attachChatPhotoToPost: vi.fn(), replaceWithChatPhoto: vi.fn() }))
vi.mock("@/services/posts", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/posts")>(),
  createSessionShadow: vi.fn(),
  getPost: vi.fn(),
}))
vi.mock("@/services/media", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/media")>(),
  getPostMedia: vi.fn(async () => []),
}))

import { ChatPostsProvider } from "@/components/chat/attachments/ChatPostsContext"
import { setNetworksCatalog } from "@/lib/networkLimits"
import { attachChatPhotoToPost } from "@/services/chatPhotoAttach"
import { getPost } from "@/services/posts"
import { updateSessionPost } from "@/services/sessions"
import { makeConnector } from "@/test/factories"
import { networksCatalog } from "@/test/factories/networks"
import { renderWith } from "@/test/render/providers"
import { act, screen, userEvent, waitFor, within } from "@/test/render"
import type { ChatMessage, SessionPost } from "@/types/session"

import { SessionPostCard } from "./SessionPostCard"

const PHOTO = "0a1b2c3d-4e5f-6789-abcd-ef0123456789"
const media = (id: string) => ({
  id, public_url: `https://cdn.test/${id}.jpg`, media_type: "image", mime_type: "image/jpeg", file_size: 1,
  file_name: "chat-photo-1-0a1b2c3d4e5f.jpg", status: "uploaded", position: 0, uploaded_at: null, expires_at: null,
})
const messages = [{ type: "user", content: "x", timestamp: "2026-12-01T00:00:00Z", attachments: [{ id: PHOTO, n: 1, url: "https://cdn.test/p.jpg", expired: false }] }] as unknown as ChatMessage[]

async function openEditor(inChat = true) {
  const account = makeConnector({ id: "conn-x", platform: "x", platform_username: "studio" })
  vi.mocked(getPost).mockImplementation(async (id: string) => ({
    id, content: "one", media: [], segments: [{ id: "seg-2", content: "two", media: [] }, { id: "seg-3", content: "three", media: [] }],
  }) as never)
  const card = {
    id: "post-one", post: "one", parts: ["one", "two", "three"], isThread: true, model: null,
    dbPostId: "shadow-1", socialConnectionId: account.id, perConnectionSettings: {},
  } as unknown as SessionPost
  const node = (
    <SessionPostCard post={card} sessionId="studio-session" connectors={[account]} onRegenerate={vi.fn()} />
  )
  renderWith(inChat
    ? <ChatPostsProvider enabled sessionId="studio-session" posts={[card]} messages={messages} busy={false} onAttached={vi.fn()}>{node}</ChatPostsProvider>
    : node, { auth: true, referenceData: true })
  await waitFor(() => expect(getPost).toHaveBeenCalledWith("shadow-1"))
  await userEvent.click(await screen.findByText("two"))
  return screen.findAllByTestId("thread-part")
}

const partMenu = async (part: HTMLElement) => userEvent.click(within(part).getByTestId("composer-media-menu"))

beforeEach(() => {
  vi.clearAllMocks()
  setNetworksCatalog(networksCatalog())
})
afterEach(() => {
  vi.useRealTimers()
  setNetworksCatalog(networksCatalog())
})

describe("From this chat on a thread's part", () => {
  test("puts the photo on part 2, saves what is typed first and keeps the editor as it is", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const order: string[] = []
    vi.mocked(updateSessionPost).mockImplementation(async () => { order.push("save"); return { posts: [] } as never })
    vi.mocked(attachChatPhotoToPost).mockImplementation(async () => {
      order.push("attach")
      return { post_id: "shadow-1", db_post_id: null, added: true, media: [media("m1")], photo_n: 1, new_post_id: null, closed: null } as never
    })
    const parts = await openEditor()
    const third = within(parts[2]).getByRole("textbox")
    await userEvent.type(third, " and more")
    await partMenu(parts[1])
    await userEvent.click(await screen.findByTestId("composer-media-chat"))
    await userEvent.click(await screen.findByRole("button", { name: "Add Photo 1" }))

    await waitFor(() => expect(attachChatPhotoToPost).toHaveBeenCalledWith(PHOTO, "studio-session", "post-one", 2))
    expect(order.slice(0, 2)).toEqual(["save", "attach"])
    expect(vi.mocked(updateSessionPost).mock.calls[0][2].parts?.map((p) => p.content)).toEqual(["one", "two", "three and more"])
    await waitFor(() => expect(within(screen.getAllByTestId("thread-part")[1]).getByTestId("composer-media-count")).toHaveTextContent("1/20"))
    expect(third).toBeInTheDocument()
    expect(third).toHaveValue("three and more")
    // The next save lists the photo on part 2: it is never taken for one removed here.
    await act(async () => { await vi.advanceTimersByTimeAsync(1600) })
    expect(vi.mocked(updateSessionPost).mock.calls.at(-1)![2].parts?.map((p) => p.mediaIds)).toEqual([[], ["m1"], []])
    // The picker marks it on that part alone.
    await partMenu(screen.getAllByTestId("thread-part")[1])
    await userEvent.click(await screen.findByTestId("composer-media-chat"))
    expect(await screen.findByRole("button", { name: "Photo 1 is on this part" })).toBeDisabled()
  })

  test("nothing typed: nothing saved before it", async () => {
    vi.mocked(attachChatPhotoToPost).mockResolvedValue({ post_id: "shadow-1", db_post_id: null, added: true, media: [media("m1")], photo_n: 1 } as never)
    const parts = await openEditor()
    await partMenu(parts[2])
    await userEvent.click(await screen.findByTestId("composer-media-chat"))
    await userEvent.click(await screen.findByRole("button", { name: "Add Photo 1" }))
    await waitFor(() => expect(attachChatPhotoToPost).toHaveBeenCalledWith(PHOTO, "studio-session", "post-one", 3))
    expect(updateSessionPost).not.toHaveBeenCalled()
  })

  test("a save that fails puts nothing on", async () => {
    vi.mocked(updateSessionPost).mockRejectedValue(new Error("down"))
    const parts = await openEditor()
    await userEvent.type(within(parts[2]).getByRole("textbox"), "!")
    await partMenu(parts[1])
    await userEvent.click(await screen.findByTestId("composer-media-chat"))
    await userEvent.click(await screen.findByRole("button", { name: "Add Photo 1" }))
    await waitFor(() => expect(updateSessionPost).toHaveBeenCalled())
    expect(attachChatPhotoToPost).not.toHaveBeenCalled()
  })

  test("shut on a part with nothing on it", async () => {
    const parts = await openEditor()
    await userEvent.clear(within(parts[2]).getByRole("textbox"))
    await partMenu(parts[2])
    expect(await screen.findByTestId("composer-media-chat")).toHaveAttribute("aria-disabled", "true")
  })

  test("is not offered with no chat around", async () => {
    const parts = await openEditor(false)
    await partMenu(parts[1])
    expect(await screen.findByTestId("composer-media-upload")).toBeInTheDocument()
    expect(screen.queryByTestId("composer-media-chat")).toBeNull()
  })
})
