import { fireEvent, screen, waitFor } from "@testing-library/react"
import { beforeEach, expect, it, vi } from "vitest"
import { toast } from "sonner"
import { getPost, updatePost, updatePostStatus } from "@/services/posts"
import { cancelScheduledPost } from "@/services/scheduled-posts"
import { makePost, makeThreadPost } from "@/test/factories/posts"
import { makeConnector, makeXConnector } from "@/test/factories/connectors"
import { makeScheduledPost } from "@/test/factories/scheduling"
import { act, IntlWrapper, renderHook, renderWithProviders, userEvent, within } from "@/test/render"
import type { Post } from "@/types/post"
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
  useAuth: () => ({ user: { id: "u1", name: "Tester", avatar_url: null }, refreshUser: vi.fn() }),
}))
vi.mock("@/hooks/useReferenceData", () => ({ useReferenceData: () => ({ data: undefined }) }))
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

it("publishes the saved thread parts after a direct Drafts edit", async () => {
  const connector = makeXConnector({ id: "conn-a", platform_username: "alice" })
  let saved: Post = makeThreadPost(
    [{ content: "First tip" }, { content: "Old second tip" }],
    {
      id: "p1", status: "draft", socialConnectionId: connector.id,
      socialConnectionPlatform: "x", socialConnectionUsername: "alice",
    },
  )
  vi.mocked(updatePost).mockImplementation(async (_id, patch) => {
    const parts = patch.parts!
    saved = {
      ...saved,
      content: parts[0].content,
      segments: parts.slice(1).map((part, index) => ({
        ...saved.segments[index], content: part.content,
      })),
    }
    return saved
  })
  vi.mocked(getPost).mockImplementation(async () => saved)

  renderWithProviders(<PostCard
    post={saved} currentStatus="draft" onPostChange={vi.fn()} connectors={[connector]}
  />)
  await userEvent.click(screen.getByText("Old second tip"))
  const second = await screen.findByPlaceholderText("Add part 2...")
  fireEvent.change(second, { target: { value: "New second tip" } })

  await userEvent.click(screen.getByRole("button", { name: "Post to @alice" }))
  const confirm = await screen.findByRole("alertdialog")
  await userEvent.click(within(confirm).getByRole("button", { name: "Post" }))

  await waitFor(() => expect(publish.dispatchPublish).toHaveBeenCalled())
  expect(updatePost).toHaveBeenCalledWith("p1", expect.objectContaining({
    parts: expect.arrayContaining([expect.objectContaining({ content: "New second tip" })]),
  }))
  expect(getPost).toHaveBeenCalledWith("p1")
  expect(publish.dispatchPublish.mock.calls[0][2]).toBe("First tip")
  expect(publish.dispatchPublish.mock.calls[0][9]).toEqual(["First tip", "New second tip"])
})

it("waits for an in-flight Drafts body save before direct publish", async () => {
  const connector = makeXConnector({ id: "conn-a", platform_username: "alice" })
  let saved = makePost({
    id: "p2", content: "Old copy", socialConnectionId: connector.id,
    socialConnectionPlatform: "x", socialConnectionUsername: "alice",
  })
  let finishSave!: (post: Post) => void
  vi.mocked(updatePost).mockImplementation(() => new Promise<Post>((resolve) => { finishSave = resolve }))
  vi.mocked(getPost).mockImplementation(async () => saved)

  renderWithProviders(<PostCard
    post={saved} currentStatus="draft" onPostChange={vi.fn()} connectors={[connector]}
  />)
  fireEvent.click(screen.getByTestId("network-post-card"))
  const body = screen.getByTestId("post-body")
  fireEvent.change(body, { target: { value: "New saved copy" } })
  fireEvent.blur(body)
  await userEvent.click(screen.getByRole("button", { name: "Post to @alice" }))
  const confirm = await screen.findByRole("alertdialog")
  const click = userEvent.click(within(confirm).getByRole("button", { name: "Post" }))
  await waitFor(() => expect(updatePost).toHaveBeenCalledTimes(1))
  expect(getPost).not.toHaveBeenCalled()
  expect(publish.dispatchPublish).not.toHaveBeenCalled()

  saved = { ...saved, content: "New saved copy" }
  finishSave(saved)
  await click
  await waitFor(() => expect(publish.dispatchPublish).toHaveBeenCalled())
  expect(getPost).toHaveBeenCalledWith("p2")
  expect(publish.dispatchPublish.mock.calls[0][2]).toBe("New saved copy")
})

it("saves a newer Drafts edit typed during the prior save before publishing", async () => {
  const connector = makeXConnector({ id: "conn-a", platform_username: "alice" })
  let saved = makePost({ id: "p3", content: "Old", socialConnectionId: connector.id,
    socialConnectionPlatform: "x", socialConnectionUsername: "alice" })
  const resolves: Array<(post: Post) => void> = []
  vi.mocked(updatePost).mockImplementation(() => new Promise<Post>((resolve) => { resolves.push(resolve) }))
  vi.mocked(getPost).mockImplementation(async () => saved)
  renderWithProviders(<PostCard post={saved} currentStatus="draft" onPostChange={vi.fn()} connectors={[connector]} />)
  fireEvent.click(screen.getByTestId("network-post-card"))
  const body = screen.getByTestId("post-body")
  fireEvent.change(body, { target: { value: "First edit" } })
  fireEvent.blur(body)
  await waitFor(() => expect(updatePost).toHaveBeenCalledTimes(1))
  // The blur returned the card to its X post: a second click opens the editor again.
  fireEvent.click(screen.getByTestId("network-post-card"))
  fireEvent.change(screen.getByTestId("post-body"), { target: { value: "Second edit" } })
  await userEvent.click(screen.getByRole("button", { name: "Post to @alice" }))
  const confirm = await screen.findByRole("alertdialog")
  const click = userEvent.click(within(confirm).getByRole("button", { name: "Post" }))
  saved = { ...saved, content: "First edit" }
  resolves[0](saved)
  await waitFor(() => expect(updatePost).toHaveBeenCalledTimes(2))
  expect(updatePost).toHaveBeenLastCalledWith("p3", expect.objectContaining({ content: "Second edit" }))
  expect(publish.dispatchPublish).not.toHaveBeenCalled()
  saved = { ...saved, content: "Second edit" }
  resolves[1](saved)
  await click
  await waitFor(() => expect(publish.dispatchPublish).toHaveBeenCalled())
  expect(publish.dispatchPublish.mock.calls[0][2]).toBe("Second edit")
})

it("keeps the Drafts edit and reports a save failure at Post time", async () => {
  const connector = makeXConnector({ id: "conn-a", platform_username: "alice" })
  const saved = makePost({ id: "p4", content: "Old", socialConnectionId: connector.id,
    socialConnectionPlatform: "x", socialConnectionUsername: "alice" })
  vi.mocked(updatePost).mockRejectedValueOnce(new Error("offline"))
  vi.mocked(getPost).mockImplementation(async () => saved)
  renderWithProviders(<PostCard post={saved} currentStatus="draft" onPostChange={vi.fn()} connectors={[connector]} />)
  fireEvent.click(screen.getByTestId("network-post-card"))
  const body = screen.getByTestId("post-body")
  fireEvent.change(body, { target: { value: "Unsent copy" } })
  await userEvent.click(screen.getByRole("button", { name: "Post to @alice" }))
  const confirm = await screen.findByRole("alertdialog")
  await userEvent.click(within(confirm).getByRole("button", { name: "Post" }))
  await waitFor(() => expect(updatePost).toHaveBeenCalled())
  expect(body).toHaveValue("Unsent copy")
  expect(toast.error).toHaveBeenCalledWith("Couldn't save post. Try again.")
  expect(publish.dispatchPublish).not.toHaveBeenCalled()
})

it("sends a draft for three accounts to Edit & Schedule under Publish now, never to one account", async () => {
  const x = makeXConnector({ id: "conn-x", platform_username: "alice" })
  const threads = makeXConnector({ id: "conn-t", platform: "threads", platform_username: "bob" })
  const sky = makeXConnector({ id: "conn-b", platform: "bluesky", platform_username: "sky" })
  const post = makePost({
    id: "p3", status: "draft", content: "For everyone", socialConnectionId: x.id,
    perConnectionSettings: { [threads.id]: { target: true }, [sky.id]: { target: true } },
  })
  renderWithProviders(<PostCard post={post} currentStatus="draft" onPostChange={vi.fn()} connectors={[x, threads, sky]} />)

  expect(screen.queryByRole("button", { name: "Post to @alice" })).not.toBeInTheDocument()
  await userEvent.click(screen.getByRole("button", { name: "Publish to 3 channels…" }))
  expect(await screen.findByTestId("schedule-modal")).toHaveAttribute("data-publish-now", "true")
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument()
  expect(publish.dispatchPublish).not.toHaveBeenCalled()
})

it("asks before posting a one-account draft and says it goes out now, then to the Archive", async () => {
  const x = makeXConnector({ id: "conn-x", platform_username: "alice" })
  const post = makePost({ id: "p4", status: "draft", content: "Just X", socialConnectionId: x.id })
  renderWithProviders(<PostCard post={post} currentStatus="draft" onPostChange={vi.fn()} connectors={[x]} />)

  await userEvent.click(screen.getByRole("button", { name: "Post to @alice" }))
  const confirm = await screen.findByRole("alertdialog")
  expect(within(confirm).getByText("Publishes now. You'll find it under Published.")).toBeInTheDocument()
})

it("publishes a post scheduled on its one account with no question about that schedule", async () => {
  const x = makeXConnector({ id: "conn-x", platform_username: "alice" })
  const post = makePost({ id: "p5", status: "scheduled", content: "Just X", socialConnectionId: x.id })
  vi.mocked(getPost).mockResolvedValue(post)
  renderWithProviders(
    <PostCard
      post={post} currentStatus="scheduled" onPostChange={vi.fn()} connectors={[x]}
      scheduledPosts={[makeScheduledPost({ postId: post.id, socialConnectionId: x.id, status: "pending" })]}
      vocabulary={{ preview: true }}
    />,
  )

  await userEvent.click(screen.getByRole("button", { name: "More ways to place this post" }))
  await userEvent.click(await screen.findByRole("menuitem", { name: "Publish now…" }))
  const confirm = await screen.findByRole("alertdialog")
  expect(within(confirm).getByText(/The scheduled delivery is cancelled, so it goes out only once\./)).toBeInTheDocument()
  await userEvent.click(within(confirm).getByRole("button", { name: "Post" }))
  await waitFor(() => expect(publish.dispatchPublish).toHaveBeenCalledTimes(1))
})

it("offers no Post to or Edit & Schedule on a draft still publishing (part 2 waiting), read on load", async () => {
  // The Drafts card kept both while its thread waited on part 2; the server refuses them (409).
  const connector = makeXConnector({ id: "conn-a", platform_username: "alice" })
  const post = makeThreadPost([{ content: "First tip" }, { content: "Second tip" }], {
    id: "p3", status: "draft", socialConnectionId: connector.id,
    socialConnectionPlatform: "x", socialConnectionUsername: "alice", publishingConnectionIds: [connector.id],
  })

  renderWithProviders(<PostCard post={post} currentStatus="draft" onPostChange={vi.fn()} connectors={[connector]} />)

  expect(await screen.findByText("First tip")).toBeInTheDocument()
  expect(screen.queryByRole("button", { name: "Post to @alice" })).toBeNull()
  expect(screen.queryByRole("button", { name: "Edit & Schedule" })).toBeNull()
})

// "Post to" an X account the card is not for still asks about the X link fee first.

it("says where an archived post went, and says so when it could not be archived (review CALENDAR-08)", async () => {
  const post = makePost({ id: "p-arch", content: "Old idea" })
  const onPostChange = vi.fn()
  renderWithProviders(<PostCard post={post} currentStatus="draft" onPostChange={onPostChange} connectors={[]} />)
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
    displayPlatform: "x", editedContent: post.content, showThreadBody: false, hasDeliveryContext: true,
    singleDeliveryConnectionId: null, account: { id: alice.id, username: "alice", avatarUrl: null, platform: "x" },
    setAccount: vi.fn(), settingsMap: {}, seedConnection: vi.fn(), mergeSettingsFromServer: vi.fn(), setIsSaving: vi.fn(),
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
