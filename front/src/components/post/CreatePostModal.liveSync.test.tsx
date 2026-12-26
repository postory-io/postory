/**
 * The open post window and the same post changed elsewhere (a chat, another tab): with nothing unsaved it shows the new
 * post, with unsaved edits it asks to reload and touches nothing; a new image alone counts. And its Open in chat.
 */
import { beforeEach, describe, expect, it, vi } from "vitest"

vi.setConfig({ testTimeout: 30_000 })
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/services/scheduled-posts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/scheduled-posts")>()),
  listPostRows: vi.fn(async () => []),
}))
vi.mock("@/services/posts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/posts")>()),
  getPost: vi.fn(), updatePost: vi.fn(), createPost: vi.fn(),
}))
vi.mock("@/services/media", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/media")>()),
  getPostMedia: vi.fn(async () => []),
}))

import { CreatePostModal } from "@/components/post/CreatePostModal"
import { onOpenPostInChat, type OpenInChatRequest } from "@/lib/openPostInChat"
import { notifyPostChanged, onPostChanged } from "@/lib/postChanged"
import { createPost, getPost, updatePost } from "@/services/posts"
import { makeXConnector } from "@/test/factories/connectors"
import { makePost } from "@/test/factories/posts"
import { renderWith } from "@/test/render/providers"
import { act, fireEvent, screen, waitFor } from "@/test/render"
import type { Post, PostMedia } from "@/types/post"

const x = makeXConnector({ id: "x-1", platform_username: "alice" })
const image = (id: string) => ({
  id, publicUrl: `https://cdn.test/${id}.png`, mediaType: "image", mimeType: "image/png", fileSize: 1, fileName: `${id}.png`,
  status: "uploaded", position: 0, uploadedAt: null, expiresAt: null,
}) as PostMedia
const saved = (over: Partial<Post> = {}) => makePost({
  id: "post-1", content: "old text", status: "draft", socialConnectionId: x.id, editVersion: "v1", media: [image("m1")], segments: [], ...over,
})
const onOpenChange = vi.fn()

async function open(post: Post | undefined = saved(), props: Partial<Parameters<typeof CreatePostModal>[0]> = {}) {
  renderWith(
    <CreatePostModal open onOpenChange={onOpenChange} connectors={[x]} filterConnectionId={null} onPostCreated={vi.fn()}
      initialPost={post} initialScheduledPosts={[]} {...props} />,
    { auth: true, referenceData: true },
  )
  await act(async () => {})
}
const box = () => screen.getByTestId("composer-modal").querySelector("textarea") as HTMLTextAreaElement
const focusWindow = () => act(async () => { window.dispatchEvent(new Event("focus")) })
const banner = () => screen.queryByTestId("composer-changed-elsewhere")

beforeEach(() => { vi.clearAllMocks() })

describe("a post changed elsewhere", () => {
  it("shows the new text when nothing is unsaved, with no banner", async () => {
    await open()
    expect(box()).toHaveValue("old text")
    vi.mocked(getPost).mockResolvedValue(saved({ content: "text from the chat", editVersion: "v2" }))
    await act(async () => { notifyPostChanged({ postId: "post-1", from: "chat" }) })
    await waitFor(() => expect(box()).toHaveValue("text from the chat"))
    expect(banner()).toBeNull()
  })

  it("becomes a thread, and one again a single post", async () => {
    await open()
    vi.mocked(getPost).mockResolvedValue(saved({
      content: "one", isThread: true, editVersion: "v2",
      segments: [{ id: "s1", position: 1, content: "two", media: [] }] as unknown as Post["segments"],
    }))
    await act(async () => { notifyPostChanged({ postId: "post-1" }) })
    await waitFor(() => expect(screen.getAllByTestId("thread-part")).toHaveLength(2))
    vi.mocked(getPost).mockResolvedValue(saved({ content: "just one", editVersion: "v3" }))
    await act(async () => { notifyPostChanged({ postId: "post-1" }) })
    await waitFor(() => expect(box()).toHaveValue("just one"))
    expect(screen.queryAllByTestId("thread-part")).toHaveLength(0)
  })

  it("keeps unsaved edits and offers Reload, which takes the new version", async () => {
    await open()
    fireEvent.change(box(), { target: { value: "my words" } })
    vi.mocked(getPost).mockResolvedValue(saved({ content: "text from the chat", editVersion: "v2" }))
    await act(async () => { notifyPostChanged({ postId: "post-1", from: "chat" }) })
    await waitFor(() => expect(banner()).toBeInTheDocument())
    expect(box()).toHaveValue("my words")
    fireEvent.click(screen.getByRole("button", { name: "Reload" }))
    await waitFor(() => expect(box()).toHaveValue("text from the chat"))
    expect(banner()).toBeNull()
  })

  it("back in focus: a new image alone is a change, the same post is none", async () => {
    await open()
    fireEvent.change(box(), { target: { value: "my words" } })
    vi.mocked(getPost).mockResolvedValue(saved())
    await focusWindow()
    expect(getPost).toHaveBeenCalled()
    expect(banner()).toBeNull()
    vi.mocked(getPost).mockResolvedValue(saved({ media: [image("m2")] }))
    await focusWindow()
    await waitFor(() => expect(banner()).toBeInTheDocument())
  })

  it("reads nothing for another post, and never in a chat card's window", async () => {
    await open(saved(), { sessionId: "chat-1" })
    await act(async () => { notifyPostChanged({ postId: "post-1" }); notifyPostChanged({ postId: "post-2" }) })
    await focusWindow()
    expect(getPost).not.toHaveBeenCalled()
  })
})

describe("Open in chat", () => {
  const asked = vi.fn<(request: OpenInChatRequest) => void>()
  beforeEach(() => onOpenPostInChat(asked))
  const press = () => act(async () => { fireEvent.click(screen.getByTestId("composer-open-in-chat")) })

  it("a saved post with nothing unsaved: closes and opens it, writing nothing", async () => {
    await open()
    await press()
    expect(updatePost).not.toHaveBeenCalled()
    expect(onOpenChange).toHaveBeenCalledWith(false)
    expect(asked).toHaveBeenCalledWith(expect.objectContaining({ postId: "post-1", source: "post_window" }))
  })

  it("saves unsaved edits first", async () => {
    await open()
    fireEvent.change(box(), { target: { value: "my words" } })
    vi.mocked(updatePost).mockResolvedValue(saved({ content: "my words", editVersion: "v2" }))
    await press()
    await waitFor(() => expect(asked).toHaveBeenCalled())
    expect(vi.mocked(updatePost).mock.calls[0]).toEqual(["post-1", expect.objectContaining({ content: "my words", expectEditVersion: "v1" })])
  })

  it("a save that fails stays open and opens no chat", async () => {
    await open()
    fireEvent.change(box(), { target: { value: "my words" } })
    vi.mocked(updatePost).mockRejectedValue(new Error("down"))
    await press()
    await waitFor(() => expect(updatePost).toHaveBeenCalled())
    expect(asked).not.toHaveBeenCalled()
    expect(box()).toHaveValue("my words")
  })

  it("a new post: off while empty, becomes a draft once written", async () => {
    await open(undefined, { initialPost: undefined })
    expect(screen.getByTestId("composer-open-in-chat")).toBeDisabled()
    fireEvent.change(box(), { target: { value: "brand new" } })
    vi.mocked(createPost).mockResolvedValue(saved({ id: "new-1", content: "brand new", media: [] }))
    await press()
    await waitFor(() => expect(asked).toHaveBeenCalledWith(expect.objectContaining({ postId: "new-1" })))
  })

  it("from a chat's card: back to that chat with the card's saved draft", async () => {
    await open(saved({ id: "shadow-1" }), { sessionId: "chat-1", savedDraftId: "draft-9" })
    await press()
    expect(asked).toHaveBeenCalledWith(expect.objectContaining({ postId: "draft-9", sessionId: "chat-1" }))
  })

  it("no button on a published post; Copy link stays", async () => {
    await open(saved({ status: "posted" as Post["status"] }))
    expect(screen.queryByTestId("composer-open-in-chat")).toBeNull()
    expect(screen.getByTestId("composer-copy-link")).toBeInTheDocument()
  })
})

it("tells the rest of a save once the window closes, and does not answer itself", async () => {
  // Node carries a BroadcastChannel between vitest's worker threads: another file's change would be heard here too.
  vi.stubGlobal("BroadcastChannel", undefined)
  const heard = vi.fn()
  const off = onPostChanged(heard)
  const view = renderWith(
    <CreatePostModal open onOpenChange={onOpenChange} connectors={[x]} filterConnectionId={null} onPostCreated={vi.fn()}
      initialPost={saved()} initialScheduledPosts={[]} />, { auth: true, referenceData: true })
  await act(async () => {})
  fireEvent.change(box(), { target: { value: "my words" } })
  vi.mocked(updatePost).mockResolvedValue(saved({ content: "my words", editVersion: "v2" }))
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Save draft" })) })
  await waitFor(() => expect(updatePost).toHaveBeenCalled())
  view.unmount()
  expect(heard).toHaveBeenCalledTimes(1)
  expect(heard).toHaveBeenCalledWith(expect.objectContaining({ postId: "post-1" }))
  expect(getPost).not.toHaveBeenCalled()
  off()
  vi.unstubAllGlobals()
})
