/**
 * The posts list draws a frozen delivery's attachments as they go out.
 *
 * A TikTok confirmation can reorder or drop photos: the draft keeps red, blue,
 * green while the approved delivery sends blue, red (`approvedMedia`, shared
 * with the calendar card and peek). The list's card (Cards) and its
 * Compact row drew the draft's three in the draft's order.
 * A row that is not frozen keeps the draft's media. A delivery that went out
 * draws what it sent: its approved order once published too, the draft's for a
 * web row with no snapshot.
 */
import { describe, expect, test, vi } from "vitest"

import { makePost, makePostMedia, makeScheduledPost, makeXConnector } from "@/test/factories"
import { renderWithProviders, screen } from "@/test/render"
import type { ApprovedDelivery, ScheduledPost } from "@/types/scheduled-post"
import { listCardVocabulary } from "@/app/[lang]/(protected)/calendar/_lib/list/listCardVocabulary"
import { PostListRow } from "@/app/[lang]/(protected)/calendar/_lib/list/PostListRow"

import { PostCard } from "./PostCard"

vi.mock("@/hooks/useAuth", () => ({
  useAuth: () => ({
    user: { id: "u1", name: "Tester", avatar_url: null },
    refreshUser: vi.fn().mockResolvedValue(undefined),
  }),
}))
vi.mock("@/hooks/useReferenceData", () => ({ useReferenceData: () => ({ data: undefined }) }))
vi.mock("@/services/posts", () => ({
  getPost: vi.fn(async (id: string) => makePost({ id })),
  updatePost: vi.fn(async (id: string) => makePost({ id })),
  updatePostStatus: vi.fn().mockResolvedValue(undefined),
  unschedulePost: vi.fn().mockResolvedValue(undefined),
  deletePost: vi.fn().mockResolvedValue(undefined),
}))
vi.mock("@/services/scheduled-posts", () => ({
  cancelScheduledPost: vi.fn().mockResolvedValue({ outcome: "cancelled" }),
  updateScheduledPost: vi.fn().mockResolvedValue({}),
  deleteScheduledPost: vi.fn().mockResolvedValue(undefined),
}))

const alice = makeXConnector({ id: "conn-a", platform_username: "alice" })
const photo = (id: string) => makePostMedia({ id, publicUrl: `https://cdn.test/${id}.jpg` })
const post = makePost({ id: "p1", status: "scheduled", media: [photo("red"), photo("blue"), photo("green")] })

const approved: ApprovedDelivery = {
  confirmedAt: "2026-11-22T09:00:00Z",
  parts: [{ content: post.content, mediaIds: ["blue", "red"], media: [photo("blue"), photo("red")] }],
  content: post.content,
  isThread: false,
  topicTag: null,
  communityId: null,
  shareWithFollowers: false,
  isGhost: false,
  source: "web",
  clientKind: null,
  clientLabel: null,
}
const row = (approvedDelivery: ApprovedDelivery | null): ScheduledPost =>
  makeScheduledPost({ postId: post.id, socialConnectionId: alice.id, status: "pending", approvedDelivery })

// The post once its frozen delivery went out: archived, delivered to alice, its one row published.
const publishedPost = { ...post, status: "archived" as const, deliveredConnectionIds: [alice.id] }
const publishedRow = (approvedDelivery: ApprovedDelivery | null): ScheduledPost =>
  makeScheduledPost({ postId: post.id, socialConnectionId: alice.id, status: "published", approvedDelivery })

const shown = () => screen.getAllByTestId("media-image").map((img) => img.getAttribute("src"))

describe("the list's card (Cards)", () => {
  const renderCard = (rows: ScheduledPost[]) =>
    renderWithProviders(
      <PostCard post={post} currentStatus="scheduled" onPostChange={vi.fn()} connectors={[alice]} scheduledPosts={rows}
        vocabulary={listCardVocabulary(post, rows, [alice], "scheduled")} />,
    )

  test("a frozen row's approved attachments, in their approved order", () => {
    renderCard([row(approved)])
    expect(shown()).toEqual(["https://cdn.test/blue.jpg", "https://cdn.test/red.jpg"])
  })

  test("a frozen row that sends no attachments: none, not the draft's", () => {
    renderCard([row({ ...approved, parts: [{ content: post.content, mediaIds: [], media: [] }] })])
    expect(screen.queryAllByTestId("media-image")).toEqual([])
  })

  test("a row that is not frozen: the draft's media", () => {
    renderCard([row(null)])
    expect(shown()).toEqual(["https://cdn.test/red.jpg", "https://cdn.test/blue.jpg", "https://cdn.test/green.jpg"])
  })

  describe("once published", () => {
    const renderPublished = (rows: ScheduledPost[]) =>
      renderWithProviders(
        <PostCard post={publishedPost} currentStatus="archived" onPostChange={vi.fn()} connectors={[alice]} scheduledPosts={rows}
          vocabulary={listCardVocabulary(publishedPost, rows, [alice], "published")} />,
      )

    test("a frozen delivery: the order it sent, not the draft's", () => {
      renderPublished([publishedRow(approved)])
      expect(shown()).toEqual(["https://cdn.test/blue.jpg", "https://cdn.test/red.jpg"])
    })

    test("a web delivery with no snapshot: the draft's media", () => {
      renderPublished([publishedRow(null)])
      expect(shown()).toEqual(["https://cdn.test/red.jpg", "https://cdn.test/blue.jpg", "https://cdn.test/green.jpg"])
    })
  })
})

describe("the list's Compact row", () => {
  const renderRow = (rows: ScheduledPost[]) =>
    renderWithProviders(
      <PostListRow post={post} tab="scheduled" currentStatus="scheduled" rows={rows} connectors={[alice]} onPostChange={vi.fn()} />,
    )
  const thumb = () => screen.getByTestId("card-media")

  test("a frozen row: its first approved photo and the approved count", () => {
    renderRow([row(approved)])
    expect(thumb()).toHaveAttribute("data-count", "2")
    expect(thumb().innerHTML).toContain("https://cdn.test/blue.jpg")
  })

  test("a frozen row that sends no attachments: no thumb", () => {
    renderRow([row({ ...approved, parts: [{ content: post.content, mediaIds: [], media: [] }] })])
    expect(screen.queryByTestId("card-media")).toBeNull()
  })

  test("a row that is not frozen: the draft's", () => {
    renderRow([row(null)])
    expect(thumb()).toHaveAttribute("data-count", "3")
    expect(thumb().innerHTML).toContain("https://cdn.test/red.jpg")
  })

  describe("once published", () => {
    const renderPublished = (rows: ScheduledPost[]) =>
      renderWithProviders(
        <PostListRow post={publishedPost} tab="published" currentStatus="archived" rows={rows} connectors={[alice]} onPostChange={vi.fn()} />,
      )

    test("a frozen delivery: its first sent photo and the sent count", () => {
      renderPublished([publishedRow(approved)])
      expect(thumb()).toHaveAttribute("data-count", "2")
      expect(thumb().innerHTML).toContain("https://cdn.test/blue.jpg")
    })

    test("a web delivery with no snapshot: the draft's", () => {
      renderPublished([publishedRow(null)])
      expect(thumb()).toHaveAttribute("data-count", "3")
      expect(thumb().innerHTML).toContain("https://cdn.test/red.jpg")
    })
  })
})
