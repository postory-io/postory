import { screen, waitFor } from "@testing-library/react"
import { beforeEach, expect, it, vi } from "vitest"
import { toast } from "sonner"
import { listCardVocabulary } from "@/app/[lang]/(protected)/calendar/_lib/list/listCardVocabulary"
import { assistantEdit } from "@/services/assistant"
import { getPost, updatePost, updatePostStatus } from "@/services/posts"
import { cancelScheduledPost } from "@/services/scheduled-posts"
import { makePost, makeThreadPost } from "@/test/factories/posts"
import { makeXConnector } from "@/test/factories/connectors"
import { makeScheduledPost } from "@/test/factories/scheduling"
import { act, IntlWrapper, renderHook, renderWithProviders, userEvent, within } from "@/test/render"
import type { ConnectorResponse } from "@/types/connector"
import type { Post } from "@/types/post"
import type { ScheduledPost } from "@/types/scheduled-post"
import { PostCard } from "./PostCard"
import { usePostCardActions } from "./usePostCardActions"

const publish = vi.hoisted(() => ({ dispatchPublish: vi.fn<(...args: unknown[]) => Promise<boolean>>(async () => true) }))
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/components/PublishTaskProvider", () => ({
  usePublishTask: () => ({
    dispatchPublish: publish.dispatchPublish,
    dispatchBatch: vi.fn(async () => true),
    activeCount: 0,
    activeConnectionIdsByPost: {},
  }),
}))
vi.mock("@/hooks/useAuth", () => ({
  useAuth: () => ({ user: { id: "u1", name: "Tester", avatar_url: null }, refreshUser: vi.fn(async () => undefined) }),
}))
vi.mock("@/hooks/useReferenceData", () => ({ useReferenceData: () => ({ data: undefined }) }))
vi.mock("@/services/assistant", () => ({ assistantEdit: vi.fn() }))
vi.mock("@/services/posts", () => ({
  getPost: vi.fn(),
  updatePost: vi.fn(),
  updatePostStatus: vi.fn(async () => undefined),
  unschedulePost: vi.fn(async () => undefined),
  deletePost: vi.fn(async () => undefined),
}))
vi.mock("@/services/scheduled-posts", () => ({
  cancelScheduledPost: vi.fn(async () => ({ outcome: "cancelled" })),
  updateScheduledPost: vi.fn(async () => ({})),
  deleteScheduledPost: vi.fn(async () => undefined),
}))

vi.mock("@/components/post/CreatePostModal", () => ({
  CreatePostModal: (props: { initialPublishNow?: boolean }) => (
    <div data-testid="schedule-modal" data-publish-now={String(!!props.initialPublishNow)} />
  ),
}))

beforeEach(() => {
  vi.clearAllMocks()
})

/** The post as the posts list shows it. */
function Card({ post, connectors, rows, onPostChange = () => {} }: {
  post: Post
  connectors: ConnectorResponse[]
  rows?: ScheduledPost[]
  onPostChange?: () => void
}) {
  return (
    <PostCard
      post={post} currentStatus={post.status} onPostChange={onPostChange} connectors={connectors} scheduledPosts={rows}
      vocabulary={listCardVocabulary(post, rows, connectors, post.status)}
    />
  )
}

const publishNow = async () => {
  await userEvent.click(screen.getByTestId("post-card-menu"))
  await userEvent.click(await screen.findByRole("menuitem", { name: "Publish now…" }))
}
/** The confirm's Post, once its price is read. */
const clickPost = async () => {
  const button = within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Post" })
  await waitFor(() => expect(button).toBeEnabled())
  await userEvent.click(button)
}

it("publishes a thread's saved parts", async () => {
  const connector = makeXConnector({ id: "conn-a", platform_username: "alice" })
  const saved = makeThreadPost([{ content: "First tip" }, { content: "Second tip" }], {
    id: "p1", status: "draft", socialConnectionId: connector.id,
    socialConnectionPlatform: "x", socialConnectionUsername: "alice",
  })
  vi.mocked(getPost).mockImplementation(async () => saved)

  renderWithProviders(<Card post={saved} connectors={[connector]} />)
  await publishNow()
  await clickPost()

  await waitFor(() => expect(publish.dispatchPublish).toHaveBeenCalled())
  expect(getPost).toHaveBeenCalledWith("p1")
  expect(updatePost).not.toHaveBeenCalled()
  expect(publish.dispatchPublish.mock.calls[0][2]).toBe("First tip")
  expect(publish.dispatchPublish.mock.calls[0][9]).toEqual(["First tip", "Second tip"])
})

it("waits for Fix & Format's save still on its way before direct publish", async () => {
  const connector = makeXConnector({ id: "conn-a", platform_username: "alice" })
  let saved = makePost({
    id: "p2", content: "Old copy", socialConnectionId: connector.id,
    socialConnectionPlatform: "x", socialConnectionUsername: "alice",
  })
  let finishSave!: (post: Post) => void
  vi.mocked(assistantEdit).mockResolvedValue({ reply: "", new_post_text: "New saved copy" })
  vi.mocked(updatePost).mockImplementation(() => new Promise<Post>((resolve) => { finishSave = resolve }))
  vi.mocked(getPost).mockImplementation(async () => saved)

  renderWithProviders(<Card post={saved} connectors={[connector]} />)
  await userEvent.click(screen.getByRole("button", { name: "Fix & Format" }))
  await waitFor(() => expect(updatePost).toHaveBeenCalledTimes(1))
  await publishNow()
  await clickPost()
  expect(updatePost).toHaveBeenCalledTimes(1)
  expect(getPost).not.toHaveBeenCalled()
  expect(publish.dispatchPublish).not.toHaveBeenCalled()

  saved = { ...saved, content: "New saved copy" }
  await act(async () => finishSave(saved))
  await waitFor(() => expect(publish.dispatchPublish).toHaveBeenCalled())
  expect(updatePost).toHaveBeenCalledTimes(1)
  expect(getPost).toHaveBeenCalledWith("p2")
  expect(publish.dispatchPublish.mock.calls[0][2]).toBe("New saved copy")
})

it("keeps the formatted copy when its save fails, and publishes only once a retry saved it", async () => {
  const connector = makeXConnector({ id: "conn-a", platform_username: "alice" })
  const saved = makePost({ id: "p4", content: "Old", socialConnectionId: connector.id,
    socialConnectionPlatform: "x", socialConnectionUsername: "alice" })
  const formatted = { ...saved, content: "Unsent copy" }
  vi.mocked(assistantEdit).mockResolvedValue({ reply: "", new_post_text: "Unsent copy" })
  vi.mocked(updatePost)
    .mockRejectedValueOnce(new Error("offline"))
    .mockRejectedValueOnce(new Error("offline"))
    .mockResolvedValue(formatted)
  vi.mocked(getPost).mockResolvedValue(formatted)
  renderWithProviders(<Card post={saved} connectors={[connector]} />)
  await userEvent.click(screen.getByRole("button", { name: "Fix & Format" }))
  await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Couldn't save post. Try again."))
  expect(screen.getByTestId("network-post-card")).toHaveTextContent("Unsent copy")

  await publishNow()
  await clickPost()
  await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(2))
  expect(screen.getByTestId("network-post-card")).toHaveTextContent("Unsent copy")
  expect(publish.dispatchPublish).not.toHaveBeenCalled()

  await publishNow()
  await clickPost()
  await waitFor(() => expect(publish.dispatchPublish).toHaveBeenCalled())
  expect(updatePost).toHaveBeenLastCalledWith("p4", expect.objectContaining({ content: "Unsent copy" }))
  expect(publish.dispatchPublish.mock.calls[0][2]).toBe("Unsent copy")
})

it("sends a draft for three accounts to the composer under Publish now, never to one account", async () => {
  const x = makeXConnector({ id: "conn-x", platform_username: "alice" })
  const threads = makeXConnector({ id: "conn-t", platform: "threads", platform_username: "bob" })
  const sky = makeXConnector({ id: "conn-b", platform: "bluesky", platform_username: "sky" })
  const post = makePost({
    id: "p3", status: "draft", content: "For everyone", socialConnectionId: x.id,
    perConnectionSettings: { [threads.id]: { target: true }, [sky.id]: { target: true } },
  })
  renderWithProviders(<Card post={post} connectors={[x, threads, sky]} />)

  await publishNow()
  expect(await screen.findByTestId("schedule-modal")).toHaveAttribute("data-publish-now", "true")
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument()
  expect(publish.dispatchPublish).not.toHaveBeenCalled()
})

it("publishes a post scheduled on its one account with no question about that schedule", async () => {
  const x = makeXConnector({ id: "conn-x", platform_username: "alice" })
  const post = makePost({ id: "p5", status: "scheduled", content: "Just X", socialConnectionId: x.id })
  vi.mocked(getPost).mockResolvedValue(post)
  renderWithProviders(
    <Card
      post={post} connectors={[x]}
      rows={[makeScheduledPost({ postId: post.id, socialConnectionId: x.id, status: "pending" })]}
    />,
  )

  await userEvent.click(screen.getByRole("button", { name: "More ways to place this post" }))
  await userEvent.click(await screen.findByRole("menuitem", { name: "Publish now…" }))
  const confirm = await screen.findByRole("alertdialog")
  expect(within(confirm).getByText(/The scheduled delivery is cancelled, so it goes out only once\./)).toBeInTheDocument()
  await clickPost()
  await waitFor(() => expect(publish.dispatchPublish).toHaveBeenCalledTimes(1))
})

it("asks first, and leaves the archive to the worker once the post is out: archiving here would cancel a delivery scheduled since", async () => {
  const x = makeXConnector({ id: "conn-x", platform_username: "alice" })
  const post = makePost({ id: "p6", status: "draft", content: "Just X", socialConnectionId: x.id })
  vi.mocked(getPost).mockResolvedValue(post)
  const onPostChange = vi.fn()
  renderWithProviders(<Card post={post} onPostChange={onPostChange} connectors={[x]} />)

  await publishNow()
  expect(within(await screen.findByRole("alertdialog")).getByText("Publishes now. You'll find it under Published.")).toBeInTheDocument()
  expect(publish.dispatchPublish).not.toHaveBeenCalled()
  await clickPost()
  await waitFor(() => expect(publish.dispatchPublish).toHaveBeenCalledTimes(1))
  onPostChange.mockClear()
  await act(async () => { await (publish.dispatchPublish.mock.calls[0][7] as () => void)() })

  expect(onPostChange).toHaveBeenCalledTimes(1)
  expect(updatePostStatus).not.toHaveBeenCalled()
})

it("offers no Publish now and holds Queue on a draft still publishing (part 2 waiting), read on load", async () => {
  // The Drafts card kept both while its thread waited on part 2; the server refuses them (409).
  const connector = makeXConnector({ id: "conn-a", platform_username: "alice" })
  const post = makeThreadPost([{ content: "First tip" }, { content: "Second tip" }], {
    id: "p3", status: "draft", socialConnectionId: connector.id,
    socialConnectionPlatform: "x", socialConnectionUsername: "alice", publishingConnectionIds: [connector.id],
  })

  renderWithProviders(<Card post={post} connectors={[connector]} />)

  expect(await screen.findByText("First tip")).toBeInTheDocument()
  expect(screen.getByTestId("queue-main")).toBeDisabled()
  await userEvent.click(screen.getByTestId("post-card-menu"))
  expect(await screen.findByRole("menuitem", { name: "Duplicate" })).toBeInTheDocument()
  expect(screen.queryByRole("menuitem", { name: "Publish now…" })).toBeNull()
})

// Publish now to an X account asks about the X link fee first.

it("says where an archived post went, and says so when it could not be archived (review CALENDAR-08)", async () => {
  const post = makePost({ id: "p-arch", content: "Old idea" })
  const onPostChange = vi.fn()
  renderWithProviders(<Card post={post} onPostChange={onPostChange} connectors={[]} />)
  vi.mocked(updatePostStatus).mockRejectedValueOnce(new Error("down"))
  await userEvent.click(screen.getByRole("button", { name: "Move to Archive" }))
  await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Couldn’t archive", { description: undefined }))
  expect(toast.success).not.toHaveBeenCalled()
  expect(onPostChange).not.toHaveBeenCalled()

  await userEvent.click(screen.getByRole("button", { name: "Move to Archive" }))
  await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Post moved to archive"))
  expect(onPostChange).toHaveBeenCalledTimes(1)
})

it("publishes nothing and says so when the other deliveries could not be cancelled", async () => {
  const alice = makeXConnector({ id: "conn-a", platform_username: "alice" })
  const post = makePost({ id: "p-pc", content: "Launch", status: "scheduled", socialConnectionId: alice.id })
  const onPostChange = vi.fn()
  const { result } = renderHook(() => usePostCardActions({
    post, currentStatus: "scheduled", onPostChange, connectors: [alice],
    scheduledPosts: [makeScheduledPost({ id: "sp-b", postId: post.id, socialConnectionId: "conn-b", status: "pending" })],
    displayPlatform: "x", editedContent: post.content, showThreadBody: false,
    singleDeliveryConnectionId: null, settingsMap: {},
    setXLinkBlockOpen: vi.fn(), saveThread: async () => true, flushBody: async () => true, pendingPartsRef: { current: null },
  }), { wrapper: IntlWrapper })
  await act(async () => result.current.handleConfirmConnector(alice))
  await waitFor(() => expect(result.current.showPostWarning).toBe(true))
  vi.mocked(cancelScheduledPost).mockRejectedValueOnce(new Error("down"))
  await act(() => result.current.handlePostAndCancelSchedules())
  expect(toast.error).toHaveBeenCalledWith(
    "Couldn't cancel the deliveries, so nothing was published", { description: undefined },
  )
  // The question stays open to try again; nothing went on to the Post confirm.
  expect(result.current).toMatchObject({ showPostWarning: true, confirmConnector: null, isWarningLoading: false })
})
