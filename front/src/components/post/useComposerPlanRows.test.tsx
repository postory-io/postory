/**
 * The composer reads the opened post's whole plan itself (review
 * R3-03/R3-04): every row by its post id, however many pages — never a list's
 * one page of 500 or a caller's read that failed and came back as "no rows".
 * Until a read succeeds the plan is unresolved (nothing is sent); a failed
 * read says so and can be retried; a caller's refresh reads it again.
 */
import { act, renderHook, waitFor } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { listPostRows } from "@/services/scheduled-posts"
import { makePost } from "@/test/factories/posts"
import type { ScheduledPost } from "@/types/scheduled-post"

import { UNRESOLVED } from "./composerPlan"
import { useComposerPlanRows } from "./useComposerPlanRows"

vi.mock("@/services/scheduled-posts", () => ({ listPostRows: vi.fn() }))

const post = makePost({ id: "p1" })
const reminder = { id: "r1", postId: "p1", socialConnectionId: "a", status: "pending", mode: "reminder" } as ScheduledPost

beforeEach(() => vi.mocked(listPostRows).mockReset())

describe("useComposerPlanRows", () => {
  it("plans from the post's own complete read, never the caller's rows", async () => {
    vi.mocked(listPostRows).mockResolvedValue([reminder])
    // The caller's read failed and passed no rows.
    const { result } = renderHook(() => useComposerPlanRows({ open: true, initialPost: post, initialScheduledPosts: [] }))
    expect(result.current.planRows).toBe(UNRESOLVED)
    await waitFor(() => expect(result.current.planRows).toEqual([reminder]))
    expect(listPostRows).toHaveBeenCalledWith("p1")
  })

  it("a failed read stays unresolved, says so, and is retried", async () => {
    vi.mocked(listPostRows).mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce([reminder])
    const { result } = renderHook(() => useComposerPlanRows({ open: true, initialPost: post, initialScheduledPosts: undefined }))
    await waitFor(() => expect(result.current.planRowsFailed).toBe(true))
    expect(result.current.planRows).toBe(UNRESOLVED)
    act(() => result.current.retryPlanRows())
    await waitFor(() => expect(result.current.planRows).toEqual([reminder]))
    expect(result.current.planRowsFailed).toBe(false)
  })

  it("a caller's refresh reads again; a failed refresh keeps the last plan", async () => {
    vi.mocked(listPostRows).mockResolvedValueOnce([reminder]).mockRejectedValueOnce(new Error("offline"))
    const { result, rerender } = renderHook(
      (props: { rows: ScheduledPost[] }) => useComposerPlanRows({ open: true, initialPost: post, initialScheduledPosts: props.rows }),
      { initialProps: { rows: [] as ScheduledPost[] } },
    )
    await waitFor(() => expect(result.current.planRows).toEqual([reminder]))
    rerender({ rows: [reminder] })
    await waitFor(() => expect(listPostRows).toHaveBeenCalledTimes(2))
    expect(result.current.planRows).toEqual([reminder])
    expect(result.current.planRowsFailed).toBe(false)
  })

  it("a new post has no plan to read", () => {
    const { result } = renderHook(() => useComposerPlanRows({ open: true, initialPost: null, initialScheduledPosts: undefined }))
    expect(result.current.planRows).toEqual([])
    expect(listPostRows).not.toHaveBeenCalled()
  })
})
