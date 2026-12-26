/**
 * Delivery actions wait for the opened post's plan.
 *
 * While its rows are still being read, an opened post's accounts are unknown:
 * Add to queue, Publish now and Schedule are off (their handlers refuse too)
 * and only a text save is offered. Every delivery goes to the ticked channels
 * that can take it — never to the post's primary account when none is ticked,
 * never to an account the post already went to directly.
 */
import { renderHook } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"

import { IntlWrapper } from "@/test/render"
import { makeConnector } from "@/test/factories/connectors"
import type { ComposerFooterStage, ComposerScheduleSubmitStage } from "@/components/post/composerContext"

import { useComposerQueue } from "./useComposerQueue"
import { useComposerSplitActions } from "./useComposerSplitActions"
import { useComposerFooter } from "./useComposerFooter"

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())

const a = makeConnector({ id: "a", platform: "bluesky", platform_username: "alice" })
const b = makeConnector({ id: "b", platform: "bluesky", platform_username: "bob" })

function stage<T>(given: Record<string, unknown>): T {
  return new Proxy({
    connectors: [a, b],
    variantConnectionIds: new Set<string>(),
    selectedScheduleAccounts: new Set<string>(),
    selectedPublishAccounts: new Set<string>(),
    heldPostAccounts: new Set<string>(),
    existingRows: {},
    schedules: {},
    conflictingScheduleRows: [],
    partsOverrides: {},
    contentOverrides: {},
    commentOverrides: {},
    publishTargetErrors: {},
    publishTargetParts: {},
    scheduleTargetErrors: {},
    scheduleTargetParts: {},
    canonicalParts: () => [{ content: "hello", mediaIds: [] }],
    scheduleModeForAccount: () => "auto",
    firstComment: "",
    newPostConnectionId: "a",
    planResolved: true,
    savedRepeat: { state: null, load: "ready", retry: vi.fn(), store: vi.fn() },
    repeatUnknown: false,
    contentValid: true,
    isBusy: false,
    mediaIsUploading: false,
    deliveryMediaReady: true,
    scheduledDeliveryContentValid: true,
    scheduleMediaValid: true,
    allScheduleEntriesValid: true,
    isEditMode: true,
    publishIntent: false,
    isCreating: false,
    isSubmittingSchedule: false,
    isPublishing: false,
    mediaHasUploadErrors: false,
    initialPublishNow: false,
    onApplyContent: undefined,
    primaryButton: { label: "Update", handler: vi.fn(), disabled: false, reason: null },
    nothingToSchedule: false,
    settledState: null,
    issues: [],
    ...given,
  }, {
    get(target: Record<string, unknown>, key: string) {
      if (key in target) return target[key]
      return (target[key] = vi.fn())
    },
  }) as unknown as T
}

const queue = (given: Record<string, unknown>) =>
  renderHook(() => useComposerQueue(stage<ComposerScheduleSubmitStage>(given)), { wrapper: IntlWrapper }).result.current
const split = (given: Record<string, unknown>) =>
  renderHook(() => useComposerSplitActions(stage<ComposerFooterStage>(given)), { wrapper: IntlWrapper }).result.current
const footer = (given: Record<string, unknown>) =>
  renderHook(() => useComposerFooter(stage<ComposerFooterStage>(given)), { wrapper: IntlWrapper }).result.current

describe("delivery actions and the opened post's plan", () => {
  it("queue and Publish now never fall back to the primary account when no channel is ticked", () => {
    expect(queue({}).canQueue).toBe(false)
    const publish = split({ canQueue: true }).splitActions.find((action) => action.key === "publish")
    expect(publish?.disabled).toBe(true)
  })

  it("an account the post already went to is queued only when picked again", () => {
    const existingRows = { a: { status: "published", scheduledAt: new Date("2030-01-07T10:00:00").toISOString() } }
    const given = { variantConnectionIds: new Set(["a", "b"]), existingRows, schedules: { a: { date: "2030-01-07", time: "10:00" } } }
    expect(queue(given).queueIds).toEqual(["b"])
    expect(queue({ ...given, schedules: { a: { date: "2030-01-08", time: "10:00" } } }).queueIds).toEqual(["a", "b"])
  })

  it("while the plan is being read: no queue, Publish now or Schedule, a text save only", async () => {
    const given = {
      planResolved: false, variantConnectionIds: new Set(["a"]), selectedScheduleAccounts: new Set(["a"]),
      schedules: { a: { date: "2030-01-07", time: "10:00" } },
    }
    const ctx = stage<ComposerScheduleSubmitStage>(given)
    const queued = renderHook(() => useComposerQueue(ctx), { wrapper: IntlWrapper }).result.current
    expect(queued.canQueue).toBe(false)
    await queued.handleAddToQueue()
    expect(ctx.writeContentToServer).not.toHaveBeenCalled()
    expect(ctx.setIsSubmittingSchedule).not.toHaveBeenCalled()

    const actions = split({ ...given, canQueue: true }).splitActions
    expect(actions.find((action) => action.key === "publish")?.disabled).toBe(true)
    expect(actions.find((action) => action.key === "queue")?.disabled).toBe(true)
    expect(actions.find((action) => action.key === "draft")?.disabled).toBe(false)

    expect(footer({ ...given, planResolved: true }).scheduleDisabled).toBe(false)
    expect(footer(given).scheduleDisabled).toBe(true)
  })

  it("an Auto-plug issue keeps Add to queue off, as Schedule and Publish now", () => {
    const given = { variantConnectionIds: new Set(["a"]), canQueue: true, queueAllowed: true }
    const queueOf = (extra: Record<string, unknown>) =>
      split({ ...given, ...extra }).splitActions.find((action) => action.key === "queue")
    expect(queueOf({})?.disabled).toBe(false)
    expect(queueOf({ issues: [{ focus: { kind: "plug" } }] })?.disabled).toBe(true)
  })
})
