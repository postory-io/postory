/**
 * The Edit Post window opened from a chat offers the chat's photos in its media menu — a pick goes onto
 * the very post it edits and shows in the window, its unsaved text as it was; any other window never offers it.
 */
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest"

vi.setConfig({ testTimeout: 30_000 })
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/services/scheduled-posts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/scheduled-posts")>()),
  listPostRows: vi.fn(async () => []),
}))
vi.mock("@/services/chatPhotoAttach", () => ({ attachChatPhotoToPost: vi.fn(), replaceWithChatPhoto: vi.fn() }))
vi.mock("@/services/media", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/media")>()),
  getPostMedia: vi.fn(async () => []),
}))

import { toast } from "sonner"
import { ChatPostsProvider } from "@/components/chat/attachments/ChatPostsContext"
import { CreatePostModal } from "@/components/post/CreatePostModal"
import { setNetworksCatalog } from "@/lib/networkLimits"
import { ApiError } from "@/services/api"
import { attachChatPhotoToPost } from "@/services/chatPhotoAttach"
import { makeXConnector } from "@/test/factories/connectors"
import { networksCatalog } from "@/test/factories/networks"
import { makePost } from "@/test/factories/posts"
import { renderWith } from "@/test/render/providers"
import { act, screen, userEvent, waitFor, within } from "@/test/render"
import type { ChatMessage, SessionPost } from "@/types/session"

const PHOTO = "0a1b2c3d-4e5f-6789-abcd-ef0123456789"
const x = makeXConnector({ id: "x-1", platform_username: "alice" })
const media = (id: string, file = "chat-photo-1-0a1b2c3d4e5f.jpg") => ({
  id, public_url: `https://cdn.test/${id}.jpg`, media_type: "image", mime_type: "image/jpeg", file_size: 1,
  file_name: file, status: "uploaded", position: 0, uploaded_at: null, expires_at: null,
})
const answer = (id: string) => ({
  post_id: "post-1", db_post_id: null, added: true, media: [media("other", "x.jpg"), media(id)], media_id: id, photo_n: 1, new_post_id: null, closed: null,
})
const sent = [{ type: "user", content: "x", timestamp: "2026-12-01T00:00:00Z", attachments: [{ id: PHOTO, n: 1, url: "https://cdn.test/p.jpg", expired: false }] }] as unknown as ChatMessage[]
/** The photo is an image drawn right on post-1: its file says nothing, its card's place does. */
const drawn = [{
  type: "agent", id: "image:g1", content: "New image on post 1.", timestamp: "2026-12-01T00:00:00Z",
  cards: [{ kind: "image", chatPhotoId: PHOTO, photoN: 1, generation: { imageUrl: "https://cdn.test/p.jpg" }, placedOn: [{ sessionPostId: "board-1", number: 1, mediaId: "drawn-1" }] }],
}] as unknown as ChatMessage[]

interface Opened { post?: Partial<Parameters<typeof makePost>[0]>; messages?: ChatMessage[]; busy?: boolean; chatPostId?: string | null }

async function open({ post = {}, messages = sent, busy = false, chatPostId = "board-1" }: Opened = {}) {
  const onAttached = vi.fn()
  const board = { id: "board-1", post: "hello", savedDraftId: "post-1", perConnectionSettings: {} } as unknown as SessionPost
  renderWith(
    <ChatPostsProvider enabled sessionId="chat-1" posts={[board]} messages={messages} busy={busy} onAttached={onAttached}>
      <CreatePostModal
        open onOpenChange={vi.fn()} connectors={[x]} filterConnectionId={null} onPostCreated={vi.fn()} sessionId="chat-1"
        chatPostId={chatPostId ?? undefined}
        initialPost={makePost({ id: "post-1", content: "hello", socialConnectionId: x.id, ...post })}
        initialScheduledPosts={[]}
      />
    </ChatPostsProvider>,
    { auth: true, referenceData: true },
  )
  await act(async () => {})
  return { user: userEvent.setup({ delay: null }), onAttached }
}

const openMenu = async (user: ReturnType<typeof userEvent.setup>, within_ = screen as Pick<typeof screen, "getByTestId">) =>
  user.click(within_.getByTestId("composer-media-menu"))

beforeEach(() => {
  vi.clearAllMocks()
  setNetworksCatalog(networksCatalog())
})
afterEach(() => setNetworksCatalog(networksCatalog()))

describe("From this chat in the Edit Post window", () => {
  test("a single post: onto the post it edits, the typed text kept, marked as on this post", async () => {
    vi.mocked(attachChatPhotoToPost).mockResolvedValue(answer("m1") as never)
    const { user, onAttached } = await open()
    const box = screen.getByDisplayValue("hello")
    await user.type(box, " there")
    await openMenu(user)
    await user.click(await screen.findByTestId("composer-media-chat"))
    await user.click(await screen.findByRole("button", { name: "Add Photo 1" }))

    await waitFor(() => expect(attachChatPhotoToPost).toHaveBeenCalledWith(PHOTO, "chat-1", "board-1", undefined, { draftId: "post-1", placement: undefined }))
    await waitFor(() => expect(screen.getByTestId("composer-media-count")).toHaveTextContent(/^1\/20$/))
    expect(box).toHaveValue("hello there")
    expect(onAttached).toHaveBeenCalledOnce()
    expect(toast.success).not.toHaveBeenCalled()

    await openMenu(user)
    await user.click(await screen.findByTestId("composer-media-chat"))
    expect(await screen.findByRole("button", { name: "Photo 1 is on this post" })).toBeDisabled()
  })

  test("a thread's part 2, what is typed in part 1 kept", async () => {
    vi.mocked(attachChatPhotoToPost).mockResolvedValue(answer("m2") as never)
    const { user } = await open({ post: { isThread: true, content: "one", segments: [{ id: "seg-2", content: "two", media: [] }] as never } })
    const parts = await screen.findAllByTestId("thread-part")
    await user.type(within(parts[0]).getByRole("textbox"), "!")
    await openMenu(user, within(parts[1]))
    await user.click(await screen.findByTestId("composer-media-chat"))
    await user.click(await screen.findByRole("button", { name: "Add Photo 1" }))

    await waitFor(() => expect(within(screen.getAllByTestId("thread-part")[1]).getByTestId("composer-media-count")).toHaveTextContent(/^1\/20$/))
    const now = screen.getAllByTestId("thread-part")
    expect(within(now[0]).getByRole("textbox")).toHaveValue("one!")
    expect(within(now[0]).queryByTestId("composer-media-count")).toBeNull()
    expect(vi.mocked(attachChatPhotoToPost).mock.calls[0][4]?.draftId).toBe("post-1")
  })

  test("the post went out or away meanwhile: says so, adds nothing", async () => {
    vi.mocked(attachChatPhotoToPost).mockRejectedValue(new ApiError(409, "gone", { body: { code: "saved_draft_gone" } }))
    const { user, onAttached } = await open()
    await openMenu(user)
    await user.click(await screen.findByTestId("composer-media-chat"))
    await user.click(await screen.findByRole("button", { name: "Add Photo 1" }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("This post was published, archived or deleted since you opened it, so nothing was added."))
    expect(onAttached).not.toHaveBeenCalled()
    expect(screen.queryByTestId("composer-media-count")).toBeNull()
  })

  test("an image drawn right on this post is marked by its place, whatever its file is named", async () => {
    const { user } = await open({ messages: drawn, post: { media: [{ ...media("drawn-1"), publicUrl: "https://cdn.test/d.jpg", mediaType: "image", mimeType: "image/jpeg", fileSize: 1, fileName: "ai-image-1.jpg", uploadedAt: null, expiresAt: null }] as never } })
    await openMenu(user)
    await user.click(await screen.findByTestId("composer-media-chat"))
    expect(await screen.findByRole("button", { name: "Photo 1 is on this post" })).toBeDisabled()
  })

  test("shut while the agent's turn runs", async () => {
    const { user } = await open({ busy: true })
    await openMenu(user)
    expect(await screen.findByTestId("composer-media-chat")).toHaveAttribute("aria-disabled", "true")
  })

  test("not offered in a window no chat opened, nor with no photo in the chat", async () => {
    const { user } = await open({ chatPostId: null })
    await openMenu(user)
    expect(await screen.findByTestId("composer-media-upload")).toBeInTheDocument()
    expect(screen.queryByTestId("composer-media-chat")).toBeNull()
  })
})
