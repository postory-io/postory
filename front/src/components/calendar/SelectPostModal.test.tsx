/**
 * "Schedule an existing post": each row's status and time come
 * from that post's own delivery rows, and a pick leaves the button live for the
 * next opening.
 *
 * The rows used to be the first 500 of every row the user ever had, oldest
 * first: past 500 deliveries a scheduled post had no row and read "Draft ·
 * Edited …". The pick's spinner (selectingId) outlived the modal's close, so a
 * post picked once could not be picked again.
 *
 * A failed read showed "No drafts or scheduled posts yet" under the error toast:
 * it now shows an error state with Try again.
 */
import { beforeEach, describe, expect, test, vi } from "vitest"

import { makePost, makeScheduledPost } from "@/test/factories"
import { renderWithProviders, userEvent, waitFor } from "@/test/render"
import { listPosts } from "@/services/posts"
import { listRowsForPosts } from "@/services/scheduled-posts"

import { SelectPostModal } from "./SelectPostModal"

vi.mock("@/services/posts", () => ({ listPosts: vi.fn() }))
vi.mock("@/services/scheduled-posts", () => ({ listRowsForPosts: vi.fn() }))

const scheduled = makePost({ id: "p-sched", status: "scheduled", content: "Future post" })
const draft = makePost({ id: "p-draft", status: "draft", content: "A draft" })

beforeEach(() => {
  vi.mocked(listPosts).mockImplementation(async (status) => ({
    posts: status === "scheduled" ? [scheduled] : [draft],
    nextCursor: null,
    hasMore: false,
  }))
  vi.mocked(listRowsForPosts).mockResolvedValue([
    makeScheduledPost({ postId: "p-sched", status: "pending", scheduledAt: "2099-03-04T10:00:00Z" }),
  ])
})

function row(postId: string) {
  return document.querySelector(`[data-testid="post-pick-row"][data-post-id="${postId}"]`) as HTMLElement
}

describe("SelectPostModal", () => {
  test("reads the rows of exactly the loaded posts, so a scheduled post shows its time", async () => {
    renderWithProviders(
      <SelectPostModal open onOpenChange={() => {}} connectors={[]} onSelect={() => {}} />,
    )
    await waitFor(() => expect(row("p-sched")).toBeTruthy())
    expect(listRowsForPosts).toHaveBeenCalledWith(expect.arrayContaining(["p-sched", "p-draft"]))
    expect(row("p-sched").textContent).toContain("Scheduled")
    expect(row("p-sched").textContent).toContain("Mar 4")
    expect(row("p-sched").textContent).not.toContain("Edited")
  })

  test("a post picked once can be picked again on the next opening", async () => {
    const onSelect = vi.fn()
    const props = { onOpenChange: () => {}, connectors: [], onSelect }
    const { rerender } = renderWithProviders(<SelectPostModal open {...props} />)
    await waitFor(() => expect(row("p-sched")).toBeTruthy())
    const use = () => row("p-sched").querySelector("button") as HTMLButtonElement
    await userEvent.click(use())
    expect(onSelect).toHaveBeenCalledWith("p-sched")

    rerender(<SelectPostModal open={false} {...props} />)
    rerender(<SelectPostModal open {...props} />)
    await waitFor(() => expect(row("p-sched")).toBeTruthy())
    expect(use().disabled).toBe(false)
    await userEvent.click(use())
    expect(onSelect).toHaveBeenCalledTimes(2)
  })

  test("a failed read shows an error with Try again, never the empty copy; a retry that lands clears it", async () => {
    vi.mocked(listPosts).mockRejectedValueOnce(new Error("boom"))
    renderWithProviders(
      <SelectPostModal open onOpenChange={() => {}} connectors={[]} onSelect={() => {}} />,
    )
    const errorState = () => document.querySelector('[data-testid="select-post-load-error"]') as HTMLElement | null
    await waitFor(() => expect(errorState()).toBeTruthy())
    expect(document.body.textContent).not.toContain("No drafts or scheduled posts yet")
    expect(row("p-sched")).toBeFalsy()

    const retry = Array.from(errorState()!.querySelectorAll("button")).find((b) => b.textContent === "Try again")!
    await userEvent.click(retry)
    await waitFor(() => expect(row("p-sched")).toBeTruthy())
    expect(errorState()).toBeFalsy()
  })

  test("an aborted read sets no error state", async () => {
    vi.mocked(listPosts).mockRejectedValue(Object.assign(new Error("aborted"), { name: "AbortError" }))
    renderWithProviders(
      <SelectPostModal open onOpenChange={() => {}} connectors={[]} onSelect={() => {}} />,
    )
    await waitFor(() => expect(document.body.textContent).toContain("No drafts or scheduled posts yet"))
    expect(document.querySelector('[data-testid="select-post-load-error"]')).toBeFalsy()
  })
})
