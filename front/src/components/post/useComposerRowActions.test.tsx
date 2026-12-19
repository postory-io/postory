/**
 * The composer's per-row Cancel.
 *
 * The row's own Cancel, and an AI app's approved row however it is cancelled,
 * go with `returnToDraft`, so the post goes back to Drafts once nothing else
 * of it is queued or out — a user's prod symptom was a post left in
 * Scheduled after its sends were cancelled. The row's Cancel on the last
 * channel closes the composer on the draft; an approved row unticked keeps it
 * open and drops the rows the server no longer has, so a later save never
 * names them. A normal row unticked sends a plain cancel.
 */
import { useState } from "react"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { act, IntlWrapper, renderHook } from "@/test/render"
import { makeScheduledPost } from "@/test/factories/scheduling"
import * as scheduled from "@/services/scheduled-posts"
import { ApiError } from "@/services/api"
import type { AccountSchedule } from "@/components/post/accountSchedule"
import type { ComposerPublishStage } from "@/components/post/composerContext"
import type { ScheduledPost } from "@/types/scheduled-post"

import { useComposerRowActions } from "./useComposerRowActions"

vi.mock("@/services/scheduled-posts", () => ({
  cancelDelivery: vi.fn(),
  cancelScheduledPost: vi.fn(),
  deleteScheduledPost: vi.fn(),
  publishNow: vi.fn(),
  updateScheduledPost: vi.fn(),
}))
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())

const POST_ID = "post-1"

const approvedDelivery = {
  confirmedAt: "2026-11-07T08:43:44Z",
  parts: [{ content: "approved copy", mediaIds: [] }],
  content: "approved copy",
  isThread: false,
  topicTag: null,
  communityId: null,
  shareWithFollowers: true,
  isGhost: false,
  source: "mcp",
  clientKind: "ai_app" as const,
  clientLabel: "ChatGPT",
}

function useHarness(
  rows: Record<string, ScheduledPost>,
  cancelId: string,
  action: NonNullable<ComposerPublishStage["rowActionPending"]> = { type: "cancel", id: cancelId },
  save: Partial<ComposerPublishStage> = {},
) {
  const [existingRows, setExistingRows] = useState(rows)
  const [selected, setSelected] = useState(new Set(Object.keys(rows)))
  const [schedules, setSchedules] = useState<Record<string, AccountSchedule>>(
    Object.fromEntries(Object.keys(rows).map((id) => [id, { date: "2026-11-08", time: "09:00" }])),
  )
  const [conflicting, setConflicting] = useState<ScheduledPost[]>([])
  const [pending, setPending] = useState<ComposerPublishStage["rowActionPending"]>(action)
  const [membershipEdited, setMembershipEdited] = useState(false)
  // Stable across renders, so the test reads the spies the hook actually called.
  const [onOpenChange] = useState(() => vi.fn())
  const [onScheduledChange] = useState(() => vi.fn())
  const stage: Partial<ComposerPublishStage> = {
    onOpenChange,
    onPostCreated: vi.fn(),
    onScheduledChange,
    setHasPendingEdits: vi.fn(),
    setSelectedScheduleAccounts: setSelected,
    setSchedules,
    existingRows,
    setExistingRows,
    conflictingScheduleRows: conflicting,
    setConflictingScheduleRows: setConflicting,
    rowActionPending: pending,
    setRowActionPending: setPending,
    setIsRowActionLoading: vi.fn(),
    rowActionHandle: "me",
    resetState: vi.fn(),
    ensureDeliveryMediaReady: () => true,
    // No X root link here: the price acknowledgement never opens.
    xLinkPrice: { guard: () => false } as unknown as ComposerPublishStage["xLinkPrice"],
    setMembershipEdited,
    ...save,
  }
  const actions = useComposerRowActions(stage as ComposerPublishStage)
  return { actions, existingRows, selected, schedules, pending, onOpenChange, onScheduledChange, membershipEdited }
}

describe("composer row Cancel", () => {
  beforeEach(() => vi.clearAllMocks())

  it("the last channel's Cancel returns the post to Drafts and closes the composer", async () => {
    const frozen = makeScheduledPost({
      id: "row-x", postId: POST_ID, socialConnectionId: "x", status: "pending",
      createdVia: "mcp", approvedDelivery,
    })
    const settled = makeScheduledPost({
      id: "row-bsky", postId: POST_ID, socialConnectionId: "bsky", status: "cancelled",
    })
    // The post went back to Drafts: none of its rows is left.
    vi.mocked(scheduled.cancelDelivery).mockResolvedValue({
      scheduledPost: { ...frozen, status: "cancelled" },
      outcome: "cancelled",
      rowsLeft: [],
    })

    const { result } = renderHook(() => useHarness({ x: frozen, bsky: settled }, "row-x"), {
      wrapper: IntlWrapper,
    })
    await act(() => result.current.actions.handleRowConfirm())

    // The calendar card's Cancel on {network} is this same call.
    expect(scheduled.cancelDelivery).toHaveBeenCalledWith("row-x", POST_ID)
    expect(result.current.pending).toBeNull()
    expect(result.current.onScheduledChange).toHaveBeenCalledWith(POST_ID)
    expect(result.current.onOpenChange).toHaveBeenCalledWith(false)
    const { toast } = await import("sonner")
    expect(toast.success).toHaveBeenCalledWith("Cancelled on X — moved to Drafts")
  })

  it("an approved row unticked returns the post to Drafts, keeps the composer open and drops the rows the server deleted", async () => {
    const frozen = makeScheduledPost({
      id: "row-x", postId: POST_ID, socialConnectionId: "x", status: "pending",
      createdVia: "mcp", approvedDelivery,
    })
    const settled = makeScheduledPost({
      id: "row-bsky", postId: POST_ID, socialConnectionId: "bsky", status: "cancelled",
    })
    vi.mocked(scheduled.cancelDelivery).mockResolvedValue({
      scheduledPost: { ...frozen, status: "cancelled" },
      outcome: "cancelled",
      rowsLeft: [],
    })

    const { result } = renderHook(
      () => useHarness({ x: frozen, bsky: settled }, "row-x", { type: "cancel", id: "row-x", leaving: true }),
      { wrapper: IntlWrapper },
    )
    await act(() => result.current.actions.handleRowConfirm())

    expect(scheduled.cancelDelivery).toHaveBeenCalledWith("row-x", POST_ID)
    expect(result.current.existingRows).toEqual({})
    expect([...result.current.selected]).toEqual([])
    expect(result.current.schedules).toEqual({})
    expect(result.current.pending).toBeNull()
    // The composer stays open; the parent refreshes.
    expect(result.current.onOpenChange).not.toHaveBeenCalled()
    expect(result.current.onScheduledChange).toHaveBeenCalled()
  })

  it("on an approved row with a sibling still queued keeps the sibling", async () => {
    const frozen = makeScheduledPost({
      id: "row-x", postId: POST_ID, socialConnectionId: "x", status: "pending",
      createdVia: "mcp", approvedDelivery,
    })
    const sibling = makeScheduledPost({
      id: "row-bsky", postId: POST_ID, socialConnectionId: "bsky", status: "pending",
      createdVia: "mcp", approvedDelivery,
    })
    vi.mocked(scheduled.cancelDelivery).mockResolvedValue({
      scheduledPost: { ...frozen, status: "cancelled" },
      outcome: "cancelled",
      rowsLeft: [{ ...frozen, status: "cancelled" }, sibling],
    })

    const { result } = renderHook(() => useHarness({ x: frozen, bsky: sibling }, "row-x"), {
      wrapper: IntlWrapper,
    })
    await act(() => result.current.actions.handleRowConfirm())

    expect(scheduled.cancelDelivery).toHaveBeenCalledWith("row-x", POST_ID)
    expect(Object.keys(result.current.existingRows)).toEqual(["bsky"])
    expect([...result.current.selected]).toEqual(["bsky"])
  })

  it("a normal row's Cancel with another channel still queued keeps the composer open", async () => {
    const row = makeScheduledPost({ id: "row-x", postId: POST_ID, socialConnectionId: "x", status: "pending" })
    const sibling = makeScheduledPost({ id: "row-bsky", postId: POST_ID, socialConnectionId: "bsky", status: "pending" })
    vi.mocked(scheduled.cancelDelivery).mockResolvedValue({
      scheduledPost: { ...row, status: "cancelled" },
      outcome: "cancelled",
      rowsLeft: [{ ...row, status: "cancelled" }, sibling],
    })

    const { result } = renderHook(() => useHarness({ x: row, bsky: sibling }, "row-x"), { wrapper: IntlWrapper })
    await act(() => result.current.actions.handleRowConfirm())

    expect(scheduled.cancelDelivery).toHaveBeenCalledWith("row-x", POST_ID)
    expect(Object.keys(result.current.existingRows)).toEqual(["bsky"])
    expect(result.current.onOpenChange).not.toHaveBeenCalled()
  })

  it("a normal row unticked sends a plain cancel and reads nothing back", async () => {
    const row = makeScheduledPost({
      id: "row-x", postId: POST_ID, socialConnectionId: "x", status: "pending",
    })
    vi.mocked(scheduled.cancelScheduledPost).mockResolvedValue({
      scheduledPost: { ...row, status: "cancelled" },
      outcome: "cancelled",
    })

    const { result } = renderHook(
      () => useHarness({ x: row }, "row-x", { type: "cancel", id: "row-x", leaving: true }),
      { wrapper: IntlWrapper },
    )
    await act(() => result.current.actions.handleRowConfirm())

    expect(scheduled.cancelScheduledPost).toHaveBeenCalledWith("row-x")
    expect(scheduled.cancelDelivery).not.toHaveBeenCalled()
    expect(result.current.existingRows).toEqual({})
  })
})

describe("a refused row action", () => {
  beforeEach(() => vi.clearAllMocks())

  it("closes its confirm and toasts the server's reason; the composer stays open", async () => {
    const { toast } = await import("sonner")
    const { ApiError } = await import("@/services/apiError")
    const row = makeScheduledPost({
      id: "row-x", postId: POST_ID, socialConnectionId: "x", status: "pending",
    })
    vi.mocked(scheduled.publishNow).mockRejectedValue(
      new ApiError(400, "An image or video on this post is no longer available.", {
        method: "POST", endpoint: "/api/v1/scheduled-posts/row-x/publish-now",
      }),
    )

    const { result } = renderHook(() => useHarness({ x: row }, "row-x", { type: "publish", id: "row-x" }), { wrapper: IntlWrapper })
    await act(() => result.current.actions.handleRowConfirm())

    expect(result.current.pending).toBeNull()
    expect(toast.error).toHaveBeenCalledWith("An image or video on this post is no longer available.")
    expect(result.current.onOpenChange).not.toHaveBeenCalled()
    expect(result.current.existingRows).toEqual({ x: row })
  })
})

describe("a confirmed row action and the post's channels", () => {
  beforeEach(() => vi.clearAllMocks())

  it("the row's own Cancel takes the channel out of the post, as unticking it would", async () => {
    const row = makeScheduledPost({ id: "row-b", postId: POST_ID, socialConnectionId: "b", status: "pending" })
    const keep = makeScheduledPost({ id: "row-a", postId: POST_ID, socialConnectionId: "a", status: "pending" })
    vi.mocked(scheduled.cancelDelivery).mockResolvedValue({ scheduledPost: { ...row, status: "cancelled" }, outcome: "cancelled", rowsLeft: [{ ...row, status: "cancelled" }, keep] })
    const { result } = renderHook(() => useHarness({ a: keep, b: row }, "row-b"), { wrapper: IntlWrapper })
    await act(() => result.current.actions.handleRowConfirm())
    expect([...result.current.selected]).toEqual(["a"])
    expect(result.current.membershipEdited).toBe(true)
  })

  it("a Skip from unticking a reminder takes the channel out; the row's own Skip is its history only", async () => {
    const reminder = makeScheduledPost({ id: "row-b", postId: POST_ID, socialConnectionId: "b", status: "pending", mode: "reminder" })
    vi.mocked(scheduled.updateScheduledPost).mockResolvedValue({ ...reminder, status: "skipped" })

    const unticked = renderHook(() => useHarness({ b: reminder }, "row-b", { type: "skip", id: "row-b", leaving: true }), { wrapper: IntlWrapper })
    await act(() => unticked.result.current.actions.handleRowConfirm())
    expect([...unticked.result.current.selected]).toEqual([])
    expect(unticked.result.current.membershipEdited).toBe(true)

    const history = renderHook(() => useHarness({ b: reminder }, "row-b", { type: "skip", id: "row-b" }), { wrapper: IntlWrapper })
    await act(() => history.result.current.actions.handleRowConfirm())
    expect([...history.result.current.selected]).toEqual(["b"])
    expect(history.result.current.membershipEdited).toBe(false)
  })
})

describe("a row's Publish now over unsaved edits", () => {
  beforeEach(() => vi.clearAllMocks())

  const row = makeScheduledPost({ id: "row-b", postId: POST_ID, socialConnectionId: "b", status: "pending" })
  const publishAction = { type: "publish" as const, id: "row-b" }
  const saveStage = (saveEditedPost: ReturnType<typeof vi.fn>, prepare: string[] | null = ["b"]) => ({
    initialPost: { id: POST_ID } as ComposerPublishStage["initialPost"],
    prepareScheduleSubmission: vi.fn(() => prepare),
    saveEditedPost,
    reportSaveFailure: vi.fn(),
  }) as unknown as Partial<ComposerPublishStage>

  it("saves the edits through Update's save, then publishes", async () => {
    const order: string[] = []
    const saveEditedPost = vi.fn(async () => { order.push("save") })
    vi.mocked(scheduled.publishNow).mockImplementation(async () => {
      order.push("publish")
      return { postId: POST_ID } as Awaited<ReturnType<typeof scheduled.publishNow>>
    })
    const { result } = renderHook(() => useHarness({ b: row }, "row-b", publishAction, saveStage(saveEditedPost)), { wrapper: IntlWrapper })
    await act(() => result.current.actions.handleRowConfirm({ saveEdits: true }))
    expect(saveEditedPost).toHaveBeenCalledWith(POST_ID, ["b"])
    expect(order).toEqual(["save", "publish"])
    expect(result.current.onOpenChange).toHaveBeenCalledWith(false)
  })

  it("a refused save publishes nothing and says why", async () => {
    const failure = new Error("409")
    const saveEditedPost = vi.fn(async () => { throw failure })
    const stage = saveStage(saveEditedPost)
    const { result } = renderHook(() => useHarness({ b: row }, "row-b", publishAction, stage), { wrapper: IntlWrapper })
    await act(() => result.current.actions.handleRowConfirm({ saveEdits: true }))
    expect(scheduled.publishNow).not.toHaveBeenCalled()
    expect(stage.reportSaveFailure).toHaveBeenCalledWith(failure, true)
    expect(result.current.pending).toBeNull()
    expect(result.current.onOpenChange).not.toHaveBeenCalled()
  })

  it("a save its own checks stop publishes nothing", async () => {
    const saveEditedPost = vi.fn()
    const { result } = renderHook(() => useHarness({ b: row }, "row-b", publishAction, saveStage(saveEditedPost, null)), { wrapper: IntlWrapper })
    await act(() => result.current.actions.handleRowConfirm({ saveEdits: true }))
    expect(saveEditedPost).not.toHaveBeenCalled()
    expect(scheduled.publishNow).not.toHaveBeenCalled()
  })

  it("with no edits the saved post is published as before", async () => {
    const saveEditedPost = vi.fn()
    vi.mocked(scheduled.publishNow).mockResolvedValue({ postId: POST_ID } as Awaited<ReturnType<typeof scheduled.publishNow>>)
    const { result } = renderHook(() => useHarness({ b: row }, "row-b", publishAction, saveStage(saveEditedPost)), { wrapper: IntlWrapper })
    await act(() => result.current.actions.handleRowConfirm())
    expect(saveEditedPost).not.toHaveBeenCalled()
    expect(scheduled.publishNow).toHaveBeenCalledWith("row-b")
  })
})

describe("a publish-now refused by a plan limit", () => {
  beforeEach(() => vi.clearAllMocks())

  const row = makeScheduledPost({ id: "row-b", postId: POST_ID, socialConnectionId: "b", status: "pending" })
  const publishAction = { type: "publish" as const, id: "row-b" }
  const creditLimit = () => new ApiError(429, { code: "credit_limit", message: "Out of credits" })

  it("with no edits: no raw toast beside the limit dialog", async () => {
    const { toast } = await import("sonner")
    vi.mocked(scheduled.publishNow).mockRejectedValue(creditLimit())
    const { result } = renderHook(() => useHarness({ b: row }, "row-b", publishAction), { wrapper: IntlWrapper })
    await act(() => result.current.actions.handleRowConfirm())
    expect(toast.error).not.toHaveBeenCalled()
  })

  it("after a save: says the edits were saved, never the raw body", async () => {
    const { toast } = await import("sonner")
    vi.mocked(scheduled.publishNow).mockRejectedValue(creditLimit())
    const save = {
      initialPost: { id: POST_ID } as ComposerPublishStage["initialPost"],
      prepareScheduleSubmission: vi.fn(() => ["b"]),
      saveEditedPost: vi.fn(async () => undefined),
      reportSaveFailure: vi.fn(),
    } as unknown as Partial<ComposerPublishStage>
    const { result } = renderHook(() => useHarness({ b: row }, "row-b", publishAction, save), { wrapper: IntlWrapper })
    await act(() => result.current.actions.handleRowConfirm({ saveEdits: true }))
    expect(toast.error).toHaveBeenCalledTimes(1)
    expect(toast.error).toHaveBeenCalledWith("Edits saved, but publishing failed", undefined)
    expect(result.current.onOpenChange).toHaveBeenCalledWith(false)
  })
})
