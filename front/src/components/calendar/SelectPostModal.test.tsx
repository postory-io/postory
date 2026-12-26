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
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest"

import { makePost, makeScheduledPost } from "@/test/factories"
import { act, fireEvent, renderWithProviders, screen, userEvent, waitFor } from "@/test/render"
import { deferred } from "@/test/support/deferred"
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

// The search looked only through the loaded 50 drafts and 50 scheduled posts.
describe("the picker's search", () => {
  afterEach(() => { vi.useRealTimers() })
  const page = (...posts: ReturnType<typeof makePost>[]) => ({ posts, nextCursor: null, hasMore: false })
  /** The two statuses' reads asked with this text (none: undefined). */
  const asked = (q: string | undefined) => vi.mocked(listPosts).mock.calls.filter((call) => call[4] === q).map((call) => call[0])
  const input = () => screen.getByPlaceholderText("Search posts…") as HTMLInputElement
  const spinning = () => document.querySelector(".animate-spin") !== null
  const open = async () => {
    vi.mocked(listPosts).mockClear()
    vi.mocked(listRowsForPosts).mockClear()
    const props = { onOpenChange: () => {}, connectors: [], onSelect: () => {} }
    const view = renderWithProviders(<SelectPostModal open {...props} />)
    await waitFor(() => expect(row("p-draft")).toBeTruthy())
    return { reopen: () => { view.rerender(<SelectPostModal open={false} {...props} />); view.rerender(<SelectPostModal open {...props} />) } }
  }

  test("asks the server once the typing settles, and shows a match whose first text lacks the words", async () => {
    const deep = makePost({ id: "p-deep", status: "draft", content: "A thread" })
    await open()
    vi.mocked(listPosts).mockImplementation(async (status, _limit, _cursor, _conn, q) =>
      q === "launch day" ? page(...(status === "draft" ? [deep] : [])) : page())
    await userEvent.type(input(), "launch day")
    // Not a word about no matches while it asks.
    expect(spinning()).toBe(true)
    expect(document.body.textContent).not.toContain("No posts match your search")
    await waitFor(() => expect(row("p-deep")).toBeTruthy())
    expect(asked("launch day")).toEqual(["scheduled", "draft"])
    expect(listRowsForPosts).toHaveBeenLastCalledWith(["p-deep"])
  })

  test("one character filters the loaded posts, with no request", async () => {
    await open()
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] })
    fireEvent.change(input(), { target: { value: "f" } })
    expect(row("p-sched")).toBeTruthy()
    expect(row("p-draft")).toBeTruthy() // "A draft" has an f too
    fireEvent.change(input(), { target: { value: "p" } })
    expect(row("p-sched")).toBeTruthy()
    expect(row("p-draft")).toBeFalsy()
    // Well past the pause a search waits for.
    await act(async () => { await vi.advanceTimersByTimeAsync(1000) })
    expect(vi.mocked(listPosts).mock.calls).toHaveLength(2)
  })

  test("an answer to an older search is dropped", async () => {
    const slow = deferred<ReturnType<typeof page>>()
    await open()
    vi.mocked(listPosts).mockImplementation(async (status, _limit, _cursor, _conn, q) => {
      if (status !== "draft") return page()
      return q === "old" ? slow.promise : page(makePost({ id: "p-new", status: "draft", content: "new" }))
    })
    await userEvent.type(input(), "old")
    await waitFor(() => expect(asked("old")).toHaveLength(2))
    await userEvent.clear(input())
    await userEvent.type(input(), "new")
    await waitFor(() => expect(row("p-new")).toBeTruthy())
    await act(async () => { slow.resolve(page(makePost({ id: "p-old", status: "draft", content: "old" }))) })
    expect(row("p-old")).toBeFalsy()
    expect(row("p-new")).toBeTruthy()
  })

  test("a failed search is asked again by Try again", async () => {
    await open()
    vi.mocked(listPosts).mockRejectedValue(new Error("boom"))
    await userEvent.type(input(), "launch")
    const again = await screen.findByRole("button", { name: "Try again" })
    vi.mocked(listPosts).mockClear()
    vi.mocked(listPosts).mockImplementation(async (status) => page(...(status === "draft" ? [draft] : [])))
    await userEvent.click(again)
    await waitFor(() => expect(row("p-draft")).toBeTruthy())
    expect(asked("launch")).toEqual(["scheduled", "draft"])
  })

  test("a pasted text over the API's 200 characters asks with 200", async () => {
    await open()
    await userEvent.click(input())
    await userEvent.paste("a".repeat(201))
    await waitFor(() => expect(asked("a".repeat(200))).toHaveLength(2))
    expect(asked("a".repeat(201))).toHaveLength(0)
  })

  test("the next opening starts with no search", async () => {
    const { reopen } = await open()
    await userEvent.type(input(), "launch")
    await waitFor(() => expect(asked("launch")).toHaveLength(2))
    vi.mocked(listPosts).mockClear()
    reopen()
    expect(input().value).toBe("")
    await waitFor(() => expect(row("p-draft")).toBeTruthy())
    expect(asked(undefined)).toEqual(["scheduled", "draft"])
    expect(asked("launch")).toHaveLength(0)
  })
})
