/**
 * The Scheduled tab's two jobs: file each post under the day it will actually
 * go out, and never tell a user with a filter on that they have nothing
 * scheduled.
 */
import { describe, expect, test, vi } from "vitest"

import {
  cancelledScheduledPost,
  failedScheduledPost,
  makePost,
  makeScheduledPost,
  makeXConnector,
} from "@/test/factories"
import { renderWithProviders, screen, userEvent } from "@/test/render"
import type { Post } from "@/types/post"
import type { ScheduledPost } from "@/types/scheduled-post"

import { ScheduledPostsList } from "./ScheduledPostsList"

vi.mock("@/components/post/PostCard", () => ({
  PostCard: ({ post }: { post: Post }) => <div data-testid={`card-${post.id}`} />,
}))

const alice = makeXConnector({ platform_username: "alice" })

const iso = (dayOffset: number) => {
  const d = new Date()
  d.setDate(d.getDate() + dayOffset)
  d.setHours(9, 0, 0, 0)
  return d.toISOString()
}

function renderList(
  posts: Post[],
  rows: ScheduledPost[],
  props: Partial<React.ComponentProps<typeof ScheduledPostsList>> = {},
) {
  const map = new Map<string, ScheduledPost[]>()
  for (const row of rows) {
    map.set(row.postId, [...(map.get(row.postId) ?? []), row])
  }
  const onPostChange = vi.fn()
  const onClearFilters = vi.fn()
  const result = renderWithProviders(
    <ScheduledPostsList
      posts={posts}
      scheduledPostsMap={map}
      connectors={[alice]}
      onPostChange={onPostChange}
      onClearFilters={onClearFilters}
      vocabularyOf={() => ({})}
      {...props}
    />,
  )
  return { ...result, onClearFilters }
}

/** Day headings, top to bottom. */
const headings = () =>
  screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)

describe("grouping", () => {
  test("a cancelled row on a past day does not file the card under that day", () => {
    const post = makePost({ id: "p1", status: "scheduled" })
    renderList(
      [post],
      [
        cancelledScheduledPost({ postId: post.id, scheduledAt: iso(-1) }),
        makeScheduledPost({ postId: post.id, status: "pending", scheduledAt: iso(1) }),
      ],
    )
    expect(headings()).toEqual(["Tomorrow"])
  })

  test("a failure is filed on its own day so it can be fixed", () => {
    const post = makePost({ id: "p1", status: "scheduled" })
    renderList([post], [failedScheduledPost("nope", { postId: post.id, scheduledAt: iso(-1) })])
    expect(headings()).toEqual(["Yesterday"])
  })

  test("today stays above future days", () => {
    const today = makePost({ id: "today", status: "scheduled" })
    const later = makePost({ id: "later", status: "scheduled" })
    renderList(
      [today, later],
      [
        makeScheduledPost({ postId: today.id, status: "pending", scheduledAt: iso(0) }),
        makeScheduledPost({ postId: later.id, status: "pending", scheduledAt: iso(1) }),
      ],
    )
    expect(headings()).toEqual(["Today", "Tomorrow"])
  })

  test("Compact renders each post's row under its day, in one box", () => {
    const post = makePost({ id: "p1", status: "scheduled" })
    renderList(
      [post],
      [makeScheduledPost({ postId: post.id, status: "pending", scheduledAt: iso(1) })],
      { renderCompactRow: (p) => <div data-testid={`row-${p.id}`} /> },
    )
    expect(headings()).toEqual(["Tomorrow"])
    expect(screen.getByTestId("row-p1")).toBeInTheDocument()
    expect(screen.queryByTestId("card-p1")).not.toBeInTheDocument()
  })
})

describe("empty list", () => {
  test("with no filter it invites the user to schedule something", () => {
    renderList([], [])
    expect(screen.getByText("Nothing scheduled")).toBeInTheDocument()
  })

  test("with an account filter it names the account and clears every filter", async () => {
    const { onClearFilters } = renderList([], [], {
      hasActiveFilter: true,
      filteredAccountLabel: "@alice",
    })
    expect(screen.getByText("No scheduled posts for @alice")).toBeInTheDocument()
    await userEvent.click(screen.getByRole("button", { name: "Clear filters" }))
    expect(onClearFilters).toHaveBeenCalledTimes(1)
  })

  test("with a text query it echoes the query", () => {
    renderList([], [], { hasActiveFilter: true, query: "launch" })
    expect(screen.getByText(/No posts match/)).toBeInTheDocument()
  })
})

describe("focus deep link", () => {
  test("the linked card pulses here too, not only on Drafts", () => {
    const post = makePost({ id: "p1", status: "scheduled" })
    const { container } = renderList(
      [post],
      [makeScheduledPost({ postId: post.id, status: "pending", scheduledAt: iso(1) })],
      { focusedPostId: "p1" },
    )
    const wrapper = container.querySelector("#post-p1")
    expect(wrapper?.className).toContain("animate-glow-focus")
  })
})
