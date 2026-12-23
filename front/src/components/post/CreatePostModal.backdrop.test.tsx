/**
 * An attached image put on a background in the post window: the tile shows it at once, the post takes it only with the
 * save (`mediaSwaps`), in every kind of post; a refused save keeps it, Discard and × forget it, a second background
 * starts from the first one's file.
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
  getPost: vi.fn(), updatePost: vi.fn(), createPost: vi.fn(), deletePost: vi.fn(async () => undefined),
}))
vi.mock("@/services/media", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/media")>()),
  getPostMedia: vi.fn(async () => []), deleteMedia: vi.fn(async () => undefined), reorderMedia: vi.fn(async () => undefined),
}))
// The window itself has its own tests: here it answers the next framed file.
let made = 0
const opened: string[] = []
vi.mock("@/components/media/backdrop/BackdropDialog", () => ({
  BackdropDialog: ({ target, onDone, onClose }: BackdropDialogProps) => target && (
    <button type="button" data-testid="fake-apply" onClick={async () => {
      opened.push(target.imageId)
      made += 1
      await onDone({ id: `framed-${made}`, url: `https://cdn.test/framed-${made}.jpg`, mime_type: "image/jpeg", file_size: 9, file_name: "framed.jpg", media_type: "image", created_at: "", used_in_posts: 0 })
      onClose()
    }}>apply</button>
  ),
}))

import type { BackdropDialogProps } from "@/components/media/backdrop/BackdropDialog"
import { CreatePostModal } from "@/components/post/CreatePostModal"
import { ApiError } from "@/services/apiError"
import { deleteMedia, reorderMedia } from "@/services/media"
import { getPost, updatePost } from "@/services/posts"
import { makeXConnector } from "@/test/factories/connectors"
import { makePost } from "@/test/factories/posts"
import { renderWith } from "@/test/render/providers"
import { act, fireEvent, screen, waitFor, within } from "@/test/render"
import type { Post, PostMedia } from "@/types/post"

const x = makeXConnector({ id: "x-1", platform_username: "alice" })
const image = (id: string, position = 0) => ({
  id, publicUrl: `https://cdn.test/${id}.png`, mediaType: "image", mimeType: "image/png", fileSize: 1, fileName: `${id}.png`,
  status: "uploaded", position, uploadedAt: null, expiresAt: null,
}) as PostMedia
const single = (over: Partial<Post> = {}) => makePost({
  id: "post-1", content: "text", status: "draft", socialConnectionId: x.id, editVersion: "v1", media: [image("m1"), image("m2", 1)], segments: [], ...over,
})
const thread = () => single({
  isThread: true, media: [image("m1")],
  segments: [{ id: "s1", position: 1, content: "two", media: [image("m3")] }] as unknown as Post["segments"],
})
const onOpenChange = vi.fn()

async function open(post: Post, props: Partial<Parameters<typeof CreatePostModal>[0]> = {}) {
  renderWith(
    <CreatePostModal open onOpenChange={onOpenChange} connectors={[x]} filterConnectionId={null} onPostCreated={vi.fn()}
      initialPost={post} initialScheduledPosts={[]} {...props} />,
    { auth: true, referenceData: true },
  )
  await act(async () => {})
}
const pane = () => screen.getByTestId("composer-editor-pane")
const tile = (id: string) => pane().querySelector(`[data-media-id="${id}"]`) as HTMLElement
const shown = (id: string) => tile(id).querySelector("img")?.getAttribute("src")
async function frame(id: string) {
  const before = made
  fireEvent.click(within(tile(id)).getByTestId("media-backdrop-badge"))
  fireEvent.click(await screen.findByTestId("fake-apply"))
  await waitFor(() => expect(shown(id)).toBe(`https://cdn.test/framed-${before + 1}.jpg`))
}
const save = () => act(async () => { fireEvent.click(screen.getByRole("button", { name: /^(Save|Save changes|Save as draft|Apply changes|Save draft)$/ })) })
const sent = () => vi.mocked(updatePost).mock.calls.at(-1)?.[1]

beforeEach(() => {
  vi.clearAllMocks()
  made = 0
  opened.length = 0
  vi.mocked(updatePost).mockImplementation(async (_id, input) => single({ content: input.content }))
})

describe("an attached image on a background", () => {
  it("shows on its tile, and goes to the post with the save, on the same attachment", async () => {
    await open(single())
    await frame("m1")
    expect(updatePost).not.toHaveBeenCalled()
    await save()
    await waitFor(() => expect(sent()?.mediaSwaps).toEqual([{ media_id: "m1", asset_id: "framed-1" }]))
    expect(deleteMedia).not.toHaveBeenCalled()
  })

  it("framed twice, starts from the first result and saves the last", async () => {
    await open(single())
    await frame("m1")
    await frame("m1")
    expect(opened).toEqual(["m1", "framed-1"])
    await save()
    await waitFor(() => expect(sent()?.mediaSwaps).toEqual([{ media_id: "m1", asset_id: "framed-2" }]))
  })

  it("a refused save keeps it on the tile, and the next one sends it again", async () => {
    await open(single())
    await frame("m1")
    vi.mocked(updatePost).mockRejectedValueOnce(new ApiError(409, "media_swap_gone"))
    await save()
    await waitFor(() => expect(updatePost).toHaveBeenCalledTimes(1))
    expect(shown("m1")).toBe("https://cdn.test/framed-1.jpg")
    await save()
    await waitFor(() => expect(updatePost).toHaveBeenCalledTimes(2))
    expect(sent()?.mediaSwaps).toEqual([{ media_id: "m1", asset_id: "framed-1" }])
  })

  it("moved after it was framed, keeps its picture and its place", async () => {
    await open(single())
    await frame("m1")
    fireEvent.click(within(tile("m1")).getByRole("button", { name: "Move right" }))
    expect(shown("m1")).toBe("https://cdn.test/framed-1.jpg")
    await save()
    await waitFor(() => expect(sent()?.mediaSwaps).toEqual([{ media_id: "m1", asset_id: "framed-1" }]))
    await waitFor(() => expect(reorderMedia).toHaveBeenCalledWith("post-1", ["m2", "m1"]))
  })

  it("taken off with ×, its new picture is not sent", async () => {
    await open(single())
    await frame("m1")
    fireEvent.click(within(tile("m1")).getByRole("button", { name: "Remove media" }))
    await waitFor(() => expect(tile("m1")).toBeNull())
    await save()
    await waitFor(() => expect(updatePost).toHaveBeenCalled())
    expect(sent()?.mediaSwaps ?? []).toEqual([])
  })

  it("Discard sends nothing: the post kept its own picture", async () => {
    await open(single())
    await frame("m1")
    fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" })
    fireEvent.click(await screen.findByRole("button", { name: "Discard changes" }))
    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false))
    expect(updatePost).not.toHaveBeenCalled()
    expect(deleteMedia).not.toHaveBeenCalled()
  })

  it("in a thread, a later part's image goes with the save", async () => {
    vi.mocked(updatePost).mockResolvedValue(thread())
    await open(thread())
    await frame("m3")
    await save()
    await waitFor(() => expect(sent()?.mediaSwaps).toEqual([{ media_id: "m3", asset_id: "framed-1" }]))
  })

  it("in a thread, stays through a look at an account's tab", async () => {
    vi.mocked(updatePost).mockResolvedValue(thread())
    const y = makeXConnector({ id: "x-2", platform_username: "bob" })
    await open(single({ ...thread(), targetConnectionIds: [x.id, y.id] } as Partial<Post>), { connectors: [x, y] })
    await frame("m3")
    fireEvent.click((await screen.findAllByTestId("composer-version-tab"))[0])
    fireEvent.click(screen.getByTestId("composer-version-tab-all"))
    await waitFor(() => expect(shown("m3")).toBe("https://cdn.test/framed-1.jpg"))
    await save()
    await waitFor(() => expect(sent()?.mediaSwaps).toEqual([{ media_id: "m3", asset_id: "framed-1" }]))
  })

  it("in a chat's card, goes in the card's own save", async () => {
    vi.mocked(getPost).mockResolvedValue(single())
    const onApplyContent = vi.fn(async (..._args: unknown[]) => undefined)
    await open(single(), { sessionId: "chat-1", onApplyContent })
    await frame("m1")
    await save()
    await waitFor(() => expect(onApplyContent).toHaveBeenCalled())
    expect(onApplyContent.mock.calls[0][4]).toMatchObject({ mediaSwaps: [{ media_id: "m1", asset_id: "framed-1" }] })
  })
})
