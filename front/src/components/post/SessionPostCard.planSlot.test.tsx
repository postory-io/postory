/**
 * A free slot of the Plan picked for a post of the chat opens that
 * card's composer on the slot's time — on the copy
 * of the card on screen alone (the column and the sheet each hold one).
 */
import { act, screen, waitFor } from "@testing-library/react"
import { expect, it, vi } from "vitest"
import { makeThreadsConnector, makeXConnector } from "@/test/factories/connectors"
import { renderWith } from "@/test/render/providers"
import { createPostFromSession } from "@/services/posts"
import type { SessionPost } from "@/types/session"
import { requestCardSchedule } from "./cardFocus"
import { SessionPostCard } from "./SessionPostCard"

vi.mock("@/services/posts", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/posts")>(),
  getPost: vi.fn(async () => { throw new Error("not needed") }),
  createPostFromSession: vi.fn(async () => ({ post: { id: "draft-1", content: "A.", segments: [], media: [] } })),
}))
vi.mock("@/services/scheduled-posts", () => ({ listScheduledPosts: vi.fn(async () => ({ scheduledPosts: [] })) }))
vi.mock("@/components/post/CreatePostModal", () => ({
  CreatePostModal: (props: { initialScheduledAt?: string; initialScheduleAll?: boolean; initialPublishNow?: boolean }) => (
    <div data-testid="modal" data-at={props.initialScheduledAt ?? "none"} data-all={String(!!props.initialScheduleAll)} data-now={String(!!props.initialPublishNow)} />
  ),
}))

const AT = "2030-01-07T10:00:00.000Z"
const x = makeXConnector({ id: "conn-x" })
const threads = makeThreadsConnector({ id: "conn-threads" })
const post = {
  id: "board-1", post: "A.", parts: null, isThread: false, model: null, dbPostId: "shadow-1", socialConnectionId: x.id,
  perConnectionSettings: { [threads.id]: { target: true } }, topicTag: null, communityId: null, shareWithFollowers: true, isGhost: false,
} as unknown as SessionPost

const renderCard = () => renderWith(
  <SessionPostCard post={post} sessionId="studio-session" connectors={[x, threads]} boundConnectionId={x.id} onRegenerate={vi.fn()} onRemove={vi.fn()} />,
  { auth: true, referenceData: true },
)

it("opens the composer on the slot's time with the post's accounts, for its own card only", async () => {
  renderCard()
  act(() => requestCardSchedule({ postId: "another", at: AT }))
  expect(screen.queryByTestId("modal")).toBeNull()
  act(() => requestCardSchedule({ postId: post.id, at: AT }))
  const modal = await screen.findByTestId("modal")
  await waitFor(() => expect(modal).toHaveAttribute("data-at", AT))
  // Its time is picked: the time panel stays shut.
  expect(modal).toHaveAttribute("data-all", "false")
  expect(modal).toHaveAttribute("data-now", "false")
})

it("stays shut on the copy that is off screen", async () => {
  vi.mocked(createPostFromSession).mockClear()
  const before = HTMLElement.prototype.checkVisibility
  HTMLElement.prototype.checkVisibility = () => false
  try {
    renderCard()
    act(() => requestCardSchedule({ postId: post.id, at: AT }))
    await act(async () => { await Promise.resolve() })
    expect(createPostFromSession).not.toHaveBeenCalled()
    expect(screen.queryByTestId("modal")).toBeNull()
  } finally {
    HTMLElement.prototype.checkVisibility = before
  }
})
