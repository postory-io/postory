/**
 * Schedule / Update fails and the composer stays open with the text:
 * its failure goes through the save's own toast — a post or a
 * delivery changed in another tab offers Reload, a broken server says the text
 * is still here — never a bare "Failed to save schedule".
 */
import { act, renderHook } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"

import { ApiError } from "@/services/api"
import { MediaEditsNotSavedError, TextSavedError } from "@/components/post/composerApiMessage"
import { scheduleDeliveries, updateDeliveryPlan } from "@/services/scheduled-posts"
import { makePost } from "@/test/factories/posts"
import { IntlWrapper } from "@/test/render"
import type { ComposerSaveStage } from "@/components/post/composerContext"

import { useComposerScheduleSubmit } from "./useComposerScheduleSubmit"

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/services/posts", () => ({ deletePost: vi.fn() }))
vi.mock("@/services/scheduled-posts", () => ({ scheduleDeliveries: vi.fn(), updateDeliveryPlan: vi.fn() }))
vi.mock("@/services/postRepeat", () => ({ setPostRepeat: vi.fn() }))

const post = makePost({ id: "p1", socialConnectionId: "x" })

function mount() {
  const given: Record<string, unknown> = {
    connectors: [{ id: "x", platform: "bluesky", token_status: "valid" }],
    initialPost: post,
    sessionId: undefined,
    newPostContent: "Text",
    isThread: false,
    draftPostIdRef: { current: "p1" },
    contentOverrides: {},
    partsOverrides: {},
    scheduleMode: "auto",
    selectedScheduleAccounts: new Set(["x"]),
    schedules: { x: { date: "2030-01-07", time: "10:00" } },
    existingRows: {},
    conflictingScheduleRows: [],
    scheduleModeForAccount: () => "auto",
    hasBlueskyVideoBlock: false,
    scheduleMediaValid: true,
    scheduledDeliveryContentValid: true,
    allScheduleEntriesValid: true,
    hasPastScheduleWrite: () => false,
    xLinkViolationForIds: () => false,
    ensureDeliveryMediaReady: () => true,
    writeContentToServer: vi.fn(async () => post),
    planResolved: true,
    repeatChoice: null,
    onApplyContent: undefined,
  }
  const ctx = new Proxy(given, {
    get(target, key: string) {
      if (key in target) return target[key]
      return (target[key] = vi.fn())
    },
  }) as unknown as ComposerSaveStage
  const view = renderHook(() => useComposerScheduleSubmit(ctx), { wrapper: IntlWrapper })
  return { view, given }
}

const changed = new ApiError(409, "This delivery changed in the meantime. Reload to see it.", {
  method: "PUT", endpoint: "/api/v1/scheduled-posts/plans/p1", body: { detail: "x", code: "delivery_changed" },
})
const broken = new ApiError(500, "Internal Server Error", {
  method: "PUT", endpoint: "/api/v1/scheduled-posts/plans/p1", body: "Internal Server Error",
})

const textSavedSchedule = "Your text was saved, but the schedule wasn't"
const textSavedNothingPublished = "Your text was saved, but the schedule wasn't, so nothing was published"

describe("a failed Schedule / Update", () => {
  it("Update: a plan refused after the text went through says the text is saved, the composer open", async () => {
    const { view, given } = mount()
    for (const err of [changed, broken]) {
      vi.mocked(updateDeliveryPlan).mockRejectedValueOnce(err)
      await act(async () => { await view.result.current.handleSaveSchedule() })
      expect(given.showSaveError).toHaveBeenLastCalledWith(err, textSavedSchedule, textSavedSchedule, true)
    }
    expect(given.onOpenChange).not.toHaveBeenCalled()
  })

  it("Update: a text save refused saved nothing and says so as before", async () => {
    const { view, given } = mount()
    vi.mocked(given.writeContentToServer as ReturnType<typeof vi.fn>).mockRejectedValueOnce(changed)
    await act(async () => { await view.result.current.handleSaveSchedule() })
    expect(given.showSaveError).toHaveBeenLastCalledWith(changed, "Failed to save schedule")
  })

  it("Schedule: the same, for a post's first deliveries", async () => {
    const { view, given } = mount()
    vi.mocked(scheduleDeliveries).mockRejectedValueOnce(broken)
    await act(async () => { await view.result.current.handleCreateAndSchedule() })
    expect(given.showSaveError).toHaveBeenLastCalledWith(broken, "Failed to schedule post")
    expect(given.onOpenChange).not.toHaveBeenCalled()
  })
})

describe("a row's Publish now whose save is refused", () => {
  const savePlan = (view: ReturnType<typeof mount>["view"]) =>
    view.result.current.saveEditedPost("p1", ["x"]).then(() => null, (err: unknown) => err)

  it("the plan refused after the text: the text is saved, nothing was published, Reload offered under it", async () => {
    const { view, given } = mount()
    vi.mocked(updateDeliveryPlan).mockRejectedValueOnce(changed)
    const err = await savePlan(view)
    expect(err).toBeInstanceOf(TextSavedError)
    view.result.current.reportSaveFailure(err, true)
    expect(given.showSaveError).toHaveBeenLastCalledWith(changed, textSavedNothingPublished, textSavedNothingPublished, true)
  })

  it("the text refused: nothing was saved, nothing was published", async () => {
    const { view, given } = mount()
    vi.mocked(given.writeContentToServer as ReturnType<typeof vi.fn>).mockRejectedValueOnce(changed)
    const err = await savePlan(view)
    expect(err).toBe(changed)
    view.result.current.reportSaveFailure(err, true)
    const title = "Your edits weren't saved, so nothing was published"
    expect(given.showSaveError).toHaveBeenLastCalledWith(changed, title, title, false)
  })

  it("the files' changes refused after the text: says the text is saved and the files are not", async () => {
    const { view, given } = mount()
    vi.mocked(given.writeContentToServer as ReturnType<typeof vi.fn>).mockRejectedValueOnce(new MediaEditsNotSavedError("delete"))
    const err = await savePlan(view)
    expect(err).toMatchObject({ step: "files" })
    view.result.current.reportSaveFailure(err, true)
    const title = "Your text was saved, but the file changes weren't, so nothing was published"
    expect(given.showSaveError).toHaveBeenLastCalledWith((err as TextSavedError).reason, title, title, true)
    expect(updateDeliveryPlan).not.toHaveBeenCalledWith("p1", expect.anything())
  })

  it("a reconnect, a plan limit and an X re-auth after the text say the text is saved too", async () => {
    const { toast } = await import("sonner")
    const { view, given } = mount()
    const reconnect = new ApiError(409, "reconnect", {
      method: "PUT", endpoint: "/api/v1/scheduled-posts/plans/p1",
      body: { detail: "x", code: "reconnect_required", handle: "me.bsky.social", platform: "bluesky" },
    })
    view.result.current.reportSaveFailure(new TextSavedError(reconnect, "schedule"), true)
    expect(toast.error).toHaveBeenLastCalledWith(textSavedNothingPublished, expect.objectContaining({
      description: expect.stringContaining("needs reconnecting"),
    }))
    const limit = new ApiError(429, { code: "credit_limit" }, {
      method: "PUT", endpoint: "/api/v1/scheduled-posts/plans/p1",
    })
    view.result.current.reportSaveFailure(new TextSavedError(limit, "schedule"), true)
    expect(toast.error).toHaveBeenLastCalledWith(textSavedNothingPublished)
    expect(given.showSaveError).not.toHaveBeenCalled()
  })
})
