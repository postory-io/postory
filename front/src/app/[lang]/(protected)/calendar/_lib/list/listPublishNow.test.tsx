/**
 * "Publish now…" in the "⋯" of the list's Cards and Compact rows:
 * one account asks in its own confirm, with that account's settings;
 * several, or a post with no text, open the composer under Publish now.
 */
import { beforeEach, describe, expect, test, vi } from "vitest"

import { makePost, makeScheduledPost, makeXConnector } from "@/test/factories"
import { renderWithProviders, screen, userEvent, waitFor, within } from "@/test/render"
import { PostCard } from "@/components/post/PostCard"
import { getPost } from "@/services/posts"
import type { Post } from "@/types/post"
import type { ScheduledPost } from "@/types/scheduled-post"

import { listCardVocabulary, type ListTab } from "./listCardVocabulary"
import { PostListRow } from "./PostListRow"

const publish = vi.hoisted(() => ({ dispatchPublish: vi.fn<(...args: unknown[]) => Promise<boolean>>(async () => true) }))
vi.mock("@/components/PublishTaskProvider", () => ({
  usePublishTask: () => ({ ...publish, dispatchBatch: vi.fn(async () => true), activeCount: 0, activeConnectionIdsByPost: {} }),
}))
vi.mock("@/hooks/useAuth", () => ({
  useAuth: () => ({ user: { id: "u1", name: "Tester", avatar_url: null }, refreshUser: vi.fn() }),
}))
vi.mock("@/hooks/useReferenceData", () => ({ useReferenceData: () => ({ data: undefined }) }))
vi.mock("@/services/postReview", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/postReview")>()),
  getReviewRequest: vi.fn(async () => null),
}))
vi.mock("@/services/posts", () => ({
  getPost: vi.fn(), updatePost: vi.fn(), updatePostStatus: vi.fn(), unschedulePost: vi.fn(), deletePost: vi.fn(),
}))
vi.mock("@/services/scheduled-posts", () => ({
  cancelScheduledPost: vi.fn(), updateScheduledPost: vi.fn(), deleteScheduledPost: vi.fn(),
}))
vi.mock("@/components/post/CreatePostModal", () => ({
  CreatePostModal: (props: { initialPublishNow?: boolean }) => (
    <div data-testid="composer" data-publish-now={String(!!props.initialPublishNow)} />
  ),
}))

const alice = makeXConnector({ id: "conn-a", platform: "threads", platform_username: "alice" })
const bob = makeXConnector({ id: "conn-b", platform: "threads", platform_username: "bob" })
const connectors = [alice, bob]
const queued = (account: typeof alice) => makeScheduledPost({
  postId: "p1", scheduledAt: new Date(Date.now() + 86_400_000).toISOString(), status: "pending",
  socialConnectionId: account.id, socialConnectionPlatform: "threads", socialConnectionUsername: account.platform_username,
})
const post = (o: Partial<Post> = {}) => makePost({
  id: "p1", status: "scheduled", content: "Ready to go", socialConnectionId: alice.id, socialConnectionPlatform: "threads", ...o,
})

type Shown = { post: Post; rows?: ScheduledPost[]; tab: ListTab }
const Card = ({ post, rows, tab }: Shown) => (
  <PostCard post={post} currentStatus={post.status} onPostChange={() => {}} connectors={connectors} scheduledPosts={rows}
    vocabulary={listCardVocabulary(post, rows, connectors, tab)} />
)
const Row = ({ post, rows, tab }: Shown) => (
  <PostListRow post={post} tab={tab} currentStatus={post.status} rows={rows} connectors={connectors} onPostChange={() => {}} />
)
const openMenu = () => userEvent.click(screen.getByTestId("post-card-menu"))
const pick = async () => {
  await openMenu()
  await userEvent.click(await screen.findByRole("menuitem", { name: "Publish now…" }))
}

beforeEach(() => vi.clearAllMocks())

describe.each([["Cards", Card], ["Compact", Row]] as const)("Publish now in the %s menu", (_name, View) => {
  test("a post scheduled on one account: its confirm names the schedule, then it goes out with its own settings", async () => {
    const saved = post({ perConnectionSettings: { [alice.id]: { topicTag: "coffee" } } })
    vi.mocked(getPost).mockResolvedValue(saved)
    renderWithProviders(<View post={saved} rows={[queued(alice)]} tab="scheduled" />)
    await pick()
    const confirm = await screen.findByRole("alertdialog")
    expect(within(confirm).getByText(/The scheduled delivery is cancelled, so it goes out only once\./)).toBeInTheDocument()
    await userEvent.click(within(confirm).getByRole("button", { name: "Post" }))
    await waitFor(() => expect(publish.dispatchPublish).toHaveBeenCalledTimes(1))
    expect(publish.dispatchPublish.mock.calls[0].slice(0, 5)).toEqual(["p1", alice.id, "Ready to go", "threads", "coffee"])
    expect(screen.queryByTestId("composer")).toBeNull()
  })

  test("once the composer moved the post to another account, its confirm names that one", async () => {
    const { rerender } = renderWithProviders(<View post={post({ status: "draft" })} tab="draft" />)
    rerender(<View post={post({ status: "draft", socialConnectionId: bob.id })} tab="draft" />)
    await pick()
    expect(await screen.findByRole("alertdialog", { name: /@bob/ })).toBeInTheDocument()
  })

  test("a post on two accounts opens the composer under Publish now", async () => {
    renderWithProviders(<View post={post()} rows={[queued(alice), queued(bob)]} tab="scheduled" />)
    await pick()
    expect(await screen.findByTestId("composer")).toHaveAttribute("data-publish-now", "true")
    expect(publish.dispatchPublish).not.toHaveBeenCalled()
  })

  test("an empty draft, and one on its way, offer none", async () => {
    const { unmount } = renderWithProviders(<View post={post({ status: "draft", content: "" })} tab="draft" />)
    await openMenu()
    expect(await screen.findByRole("menuitem", { name: "Duplicate" })).toBeInTheDocument()
    expect(screen.queryByRole("menuitem", { name: "Publish now…" })).toBeNull()
    unmount()
    renderWithProviders(<View post={post({ status: "draft", publishingConnectionIds: [alice.id] })} tab="draft" />)
    await openMenu()
    expect(await screen.findByRole("menuitem", { name: "Duplicate" })).toBeInTheDocument()
    expect(screen.queryByRole("menuitem", { name: "Publish now…" })).toBeNull()
  })
})
