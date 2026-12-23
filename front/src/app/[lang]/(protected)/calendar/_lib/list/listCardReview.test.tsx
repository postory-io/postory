/**
 * The list's cards carry the calendar card's client review mark:
 * in the Cards density's top line and the Compact row, only while the
 * post can still go out — a draft or a pending/reminded delivery — never on a
 * post that went out, and never for an expired or revoked link.
 */
import { describe, expect, test, vi } from "vitest"

import { makePost, makeScheduledPost, makeXConnector, publishedScheduledPost } from "@/test/factories"
import { renderWithProviders, screen, within } from "@/test/render"
import { PostCard } from "@/components/post/PostCard"
import type { ClientReviewSummary } from "@/services/postReview"
import type { Post } from "@/types/post"
import type { ScheduledPost } from "@/types/scheduled-post"

import { listCardVocabulary, type ListTab } from "./listCardVocabulary"
import { PostListRow } from "./PostListRow"

vi.mock("@/hooks/useAuth", () => ({
  useAuth: () => ({ user: { id: "u1", name: "Tester", avatar_url: null }, refreshUser: vi.fn() }),
}))
vi.mock("@/hooks/useReferenceData", () => ({ useReferenceData: () => ({ data: undefined }) }))
vi.mock("@/services/posts", () => ({
  getPost: vi.fn(),
  updatePost: vi.fn(),
  updatePostStatus: vi.fn(),
  unschedulePost: vi.fn(),
  deletePost: vi.fn(),
}))
vi.mock("@/services/scheduled-posts", () => ({
  cancelScheduledPost: vi.fn(),
  updateScheduledPost: vi.fn(),
  deleteScheduledPost: vi.fn(),
}))

const alice = makeXConnector({ id: "conn-a", platform_username: "alice" })
const connectors = [alice]
const soon = () => new Date(Date.now() + 86_400_000).toISOString()
const waiting: ClientReviewSummary = { status: "waiting", changed_since: false, decided_at: null }
const approvedChanged: ClientReviewSummary = { status: "approved", changed_since: true, decided_at: null }
const row = (o: Partial<ScheduledPost>) =>
  makeScheduledPost({ postId: "p1", scheduledAt: soon(), socialConnectionId: alice.id, socialConnectionPlatform: "x", socialConnectionUsername: "alice", ...o })

function Card({ post, rows, tab }: { post: Post; rows?: ScheduledPost[]; tab: ListTab }) {
  return (
    <PostCard post={post} currentStatus={tab === "published" ? post.status : tab} onPostChange={() => {}}
      connectors={connectors} scheduledPosts={rows} vocabulary={listCardVocabulary(post, rows, connectors, tab)} />
  )
}
function Row({ post, rows, tab }: { post: Post; rows?: ScheduledPost[]; tab: ListTab }) {
  return <PostListRow post={post} tab={tab} currentStatus={tab === "published" ? post.status : tab} rows={rows}
    connectors={connectors} onPostChange={() => {}} />
}

const densities = [
  ["Cards", Card, () => screen.getByTestId("list-card-top")],
  ["Compact", Row, () => screen.getByTestId("post-list-row")],
] as const

describe.each(densities)("the %s density's client review mark", (_name, View, line) => {
  test("a draft waiting on its client reads Waiting in the status line", () => {
    renderWithProviders(<View post={makePost({ id: "p1", status: "draft", clientReview: waiting })} tab="draft" />)
    const mark = within(line()).getByTestId("card-client-review")
    expect(mark).toHaveAttribute("data-status", "waiting")
    expect(mark).toHaveTextContent(/^Waiting$/)
  })

  test("a scheduled post approved, then edited, says the draft changed since", () => {
    const post = makePost({ id: "p1", status: "scheduled", clientReview: approvedChanged })
    renderWithProviders(<View post={post} rows={[row({ status: "pending" })]} tab="scheduled" />)
    const mark = within(line()).getByTestId("card-client-review")
    expect(mark).toHaveAttribute("data-changed", "true")
    expect(mark).toHaveAttribute("aria-label", "Approved — draft changed since")
  })

  test("a post that went out shows none", () => {
    const post = makePost({ id: "p1", status: "archived", publishedAt: new Date().toISOString(), clientReview: waiting })
    renderWithProviders(<View post={post} rows={[publishedScheduledPost({ postId: "p1", socialConnectionId: alice.id })]} tab="published" />)
    expect(screen.queryByTestId("card-client-review")).toBeNull()
  })

  test("a revoked link shows none", () => {
    const revoked: ClientReviewSummary = { status: "revoked", changed_since: false, decided_at: null }
    renderWithProviders(<View post={makePost({ id: "p1", status: "draft", clientReview: revoked })} tab="draft" />)
    expect(screen.queryByTestId("card-client-review")).toBeNull()
  })
})

describe.each(densities)("the %s density's repeat mark", (_name, View, line) => {
  test("a series' origin says it repeats, once; a plain post does not", () => {
    const repeats = { repeatInterval: "1w", repeatUntil: null }
    const { unmount } = renderWithProviders(
      <View post={makePost({ id: "p1", status: "scheduled" })} rows={[row({ id: "r1", ...repeats }), row({ id: "r2", ...repeats })]} tab="scheduled" />,
    )
    expect(within(line()).getAllByTestId("repeat-note")).toHaveLength(1)
    unmount()
    renderWithProviders(<View post={makePost({ id: "p1", status: "scheduled" })} rows={[row({ id: "r1" })]} tab="scheduled" />)
    expect(within(line()).queryByTestId("repeat-note")).toBeNull()
  })
})
