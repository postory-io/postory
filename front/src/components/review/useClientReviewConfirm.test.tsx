/**
 * The owner's confirm before a send of a post sent for approval (
 * S2-B fix): a post opened from the posts list carries no review state, and
 * "unknown" once skipped the check; a second click while the check read the
 * request sent the post twice.
 */
import { act, renderHook } from "@testing-library/react"
import { beforeEach, describe, expect, test, vi } from "vitest"

import { IntlWrapper, renderWithProviders, screen, userEvent, waitFor } from "@/test/render"
import type { ReviewRequest } from "@/services/postReview"

const getReviewRequest = vi.fn<(postId: string) => Promise<ReviewRequest | null>>()
vi.mock("@/services/postReview", () => ({ getReviewRequest: (id: string) => getReviewRequest(id) }))

import { useClientReviewConfirm, type SaveFirstResult } from "./useClientReviewConfirm"

const waiting = { status: "waiting", changed_since: false, decided_at: null } as unknown as ReviewRequest

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((r) => { resolve = r })
  return { promise, resolve }
}

describe("useClientReviewConfirm", () => {
  beforeEach(() => getReviewRequest.mockReset())

  test("an unknown review state reads the request and asks before the send", async () => {
    getReviewRequest.mockResolvedValue(waiting)
    const onRead = vi.fn()
    const action = vi.fn()
    const { result } = renderHook(() => useClientReviewConfirm("post-1", undefined, onRead), { wrapper: IntlWrapper })

    await act(() => result.current.guard(action)())

    expect(getReviewRequest).toHaveBeenCalledWith("post-1")
    expect(action).not.toHaveBeenCalled()
    expect(onRead).toHaveBeenCalledWith({ status: "waiting", changed_since: false, decided_at: null })
  })

  test("no request: the send goes at once", async () => {
    getReviewRequest.mockResolvedValue(null)
    const action = vi.fn()
    const { result } = renderHook(() => useClientReviewConfirm("post-1", null), { wrapper: IntlWrapper })

    await act(() => result.current.guard(action)())

    expect(action).toHaveBeenCalledTimes(1)
  })

  test("a second press while the check runs is ignored", async () => {
    const read = deferred<ReviewRequest | null>()
    getReviewRequest.mockReturnValue(read.promise)
    const action = vi.fn()
    const { result } = renderHook(() => useClientReviewConfirm("post-1", null), { wrapper: IntlWrapper })

    let first!: Promise<unknown>
    let second!: Promise<unknown>
    act(() => {
      first = result.current.guard(action)()
      second = result.current.guard(action)()
    })
    await act(async () => {
      read.resolve({ ...waiting, status: "approved" } as ReviewRequest)
      await Promise.all([first, second])
    })

    expect(getReviewRequest).toHaveBeenCalledTimes(1)
    expect(action).toHaveBeenCalledTimes(1)
  })

  test("a press while the confirm is open is ignored", async () => {
    getReviewRequest.mockResolvedValue(waiting)
    const action = vi.fn()
    const { result } = renderHook(() => useClientReviewConfirm("post-1", null), { wrapper: IntlWrapper })

    await act(() => result.current.guard(action)())
    await act(() => result.current.guard(action)())

    expect(getReviewRequest).toHaveBeenCalledTimes(1)
    expect(action).not.toHaveBeenCalled()
  })

  /**
   * The composer's send of an approved post saves the edit first and reads the
   * request again: the server's `changed_since` decides (a client
   * signature missed the first comment and an account's own comment, and
   * asked on an edit typed back). `server` stands for the request as each
   * save leaves it.
   */
  function approvedPost(afterSave: { changed_since: boolean }, scheduled = false, planPending = false) {
    let current = { ...waiting, status: "approved" } as ReviewRequest
    const calls: string[] = []
    getReviewRequest.mockImplementation(async () => { calls.push("read"); return current })
    const saveFirst = vi.fn(async () => {
      calls.push("save")
      current = { ...current, changed_since: afterSave.changed_since } as ReviewRequest
      return { saved: true, scheduled, planPending }
    })
    return { saveFirst, calls }
  }

  test.each([
    ["a first comment edited"],
    ["an account's own comment edited"],
    ["a thread part typed fast"],
  ])("%s: the save makes the approval changed since, and it asks before any send", async () => {
    const { saveFirst, calls } = approvedPost({ changed_since: true })
    const onRead = vi.fn()
    const action = vi.fn()
    const { result } = renderHook(() => useClientReviewConfirm("post-1", null, onRead, saveFirst), { wrapper: IntlWrapper })

    await act(() => result.current.guard(action)())

    expect(calls).toEqual(["read", "save", "read"])
    expect(action).not.toHaveBeenCalled()
    expect(result.current.active).toBe(true)
    expect(onRead).toHaveBeenLastCalledWith({ status: "approved", changed_since: true, decided_at: null })
  })

  test("Not now writes no schedule; Continue sends", async () => {
    const { saveFirst } = approvedPost({ changed_since: true })
    const action = vi.fn()
    function Host() {
      const { guard, dialog } = useClientReviewConfirm("post-1", null, undefined, saveFirst)
      return <><button onClick={() => { void guard(action)() }}>Schedule</button>{dialog}</>
    }
    const user = userEvent.setup()
    renderWithProviders(<Host />)

    await user.click(screen.getByRole("button", { name: "Schedule" }))
    expect(await screen.findByText("The client approved an earlier version")).toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "Not now" }))
    await waitFor(() => expect(screen.queryByTestId("client-review-confirm")).not.toBeInTheDocument())
    expect(action).not.toHaveBeenCalled()

    await user.click(screen.getByRole("button", { name: "Schedule" }))
    await user.click(await screen.findByTestId("client-review-confirm-continue"))
    expect(action).toHaveBeenCalledTimes(1)
  })

  // "Not now" after the save left the edit saved while the confirm
  // and the composer's discard still called it unsaved.
  test.each([
    ["a draft", false, false, "Your edit is saved. Continue anyway"],
    ["a scheduled post", true, false, "Your edit is saved. It goes out at the scheduled time. Continue anyway"],
    // A new time picked is not saved before the confirm.
    ["a scheduled post given a new time", true, true, "Your edit is saved. The new time isn't saved yet. Continue anyway"],
  ])("after the save on %s the confirm says the edit is saved", async (_name, scheduled, planPending, text) => {
    const { saveFirst } = approvedPost({ changed_since: true }, scheduled, planPending)
    function Host() {
      const { guard, dialog } = useClientReviewConfirm("post-1", null, undefined, saveFirst)
      return <><button onClick={() => { void guard(vi.fn())() }}>Schedule</button>{dialog}</>
    }
    const user = userEvent.setup()
    renderWithProviders(<Host />)

    await user.click(screen.getByRole("button", { name: "Schedule" }))
    expect(await screen.findByText(new RegExp(`^${text}`))).toBeInTheDocument()
  })

  test("a confirm with no save says nothing of a save", async () => {
    getReviewRequest.mockResolvedValue(waiting)
    const saveFirst = vi.fn(async (): Promise<SaveFirstResult> => ({ saved: true, scheduled: true, planPending: false }))
    function Host() {
      const { guard, dialog } = useClientReviewConfirm("post-1", null, undefined, saveFirst)
      return <><button onClick={() => { void guard(vi.fn())() }}>Schedule</button>{dialog}</>
    }
    const user = userEvent.setup()
    renderWithProviders(<Host />)

    await user.click(screen.getByRole("button", { name: "Schedule" }))
    expect(await screen.findByText(/^Continue anyway/)).toBeInTheDocument()
    expect(screen.queryByText(/Your edit is saved/)).not.toBeInTheDocument()
  })

  test("an edit typed back: the save leaves the approval unchanged and the send goes at once", async () => {
    const { saveFirst, calls } = approvedPost({ changed_since: false })
    const action = vi.fn()
    const { result } = renderHook(() => useClientReviewConfirm("post-1", null, undefined, saveFirst), { wrapper: IntlWrapper })

    await act(() => result.current.guard(action)())

    expect(calls).toEqual(["read", "save", "read"])
    expect(action).toHaveBeenCalledTimes(1)
  })

  test("a save that fails sends nothing and asks nothing", async () => {
    getReviewRequest.mockResolvedValue({ ...waiting, status: "approved" } as ReviewRequest)
    const action = vi.fn()
    const saveFirst = vi.fn(async (): Promise<SaveFirstResult> => false)
    const { result } = renderHook(() => useClientReviewConfirm("post-1", null, undefined, saveFirst), { wrapper: IntlWrapper })

    await act(() => result.current.guard(action)())

    expect(action).not.toHaveBeenCalled()
    expect(result.current.active).toBe(false)
    expect(getReviewRequest).toHaveBeenCalledTimes(1)
  })

  test.each([
    ["no request", null],
    ["a revoked link", { ...waiting, status: "revoked" }],
  ])("%s: nothing is saved first and the request is read once", async (_name, request) => {
    getReviewRequest.mockResolvedValue(request as ReviewRequest | null)
    const action = vi.fn()
    const saveFirst = vi.fn(async (): Promise<SaveFirstResult> => ({ saved: true, scheduled: false, planPending: false }))
    const { result } = renderHook(() => useClientReviewConfirm("post-1", null, undefined, saveFirst), { wrapper: IntlWrapper })

    await act(() => result.current.guard(action)())

    expect(saveFirst).not.toHaveBeenCalled()
    expect(getReviewRequest).toHaveBeenCalledTimes(1)
    expect(action).toHaveBeenCalledTimes(1)
  })

  test.each(["waiting", "changes_requested"])("%s asks as it is, saving nothing first", async (status) => {
    getReviewRequest.mockResolvedValue({ ...waiting, status } as ReviewRequest)
    const action = vi.fn()
    const saveFirst = vi.fn(async (): Promise<SaveFirstResult> => ({ saved: true, scheduled: false, planPending: false }))
    const { result } = renderHook(() => useClientReviewConfirm("post-1", null, undefined, saveFirst), { wrapper: IntlWrapper })

    await act(() => result.current.guard(action)())

    expect(saveFirst).not.toHaveBeenCalled()
    expect(action).not.toHaveBeenCalled()
    expect(result.current.active).toBe(true)
  })
})
