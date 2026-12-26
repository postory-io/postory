/**
 * The channel row's rules a review found broken (Codex review): the
 * footer's one time never re-arms a released delivery, a channel's
 * dropped version comes back only by the undo of this opening and
 * goes with the channel whichever way it left, and a post never
 * takes more channels than the API's 20.
 */
import { act, renderHook } from "@testing-library/react"
import { describe, expect, test, vi, type Mock } from "vitest"

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())

import { toast } from "sonner"
import { fireToastAction } from "@/test/fakes/toast"
import { makeConnector } from "@/test/factories/connectors"
import { IntlWrapper } from "@/test/render"
import type { ComposerScheduleControlsStage } from "@/components/post/composerContext"
import type { ScheduledPost } from "@/types/scheduled-post"

import { isoToSchedule } from "@/components/post/composerScheduleSeed"

import { useComposerChannels } from "./useComposerChannels"

const at = { date: "2030-01-07", time: "10:00" }
const x = makeConnector({ id: "x", platform: "x", platform_username: "alice" })
const bsky = makeConnector({ id: "bsky", platform: "bluesky", platform_username: "bob" })

function row(connectionId: string, status: ScheduledPost["status"]): ScheduledPost {
  return { id: `r-${connectionId}`, postId: "p1", socialConnectionId: connectionId, scheduledAt: "2030-01-07T10:00:00.000Z", status, mode: "auto" } as ScheduledPost
}

function render(extra: Record<string, unknown>) {
  const given: Record<string, unknown> = {
    open: true,
    initialPost: null,
    connectors: [x, bsky],
    postConnectionIds: new Set<string>(),
    selectedScheduleAccounts: new Set<string>(),
    selectedPublishAccounts: new Set<string>(),
    heldPostAccounts: new Set<string>(),
    existingRows: {},
    schedules: {},
    deliveryTime: at,
    perChannelTimes: false,
    contentOverrides: {},
    partsOverrides: {},
    versionBases: {},
    versionedCopyIds: new Set<string>(),
    canonicalParts: () => [{ content: "shared", mediaIds: [] }],
    newPostContent: "shared",
    isThread: false,
    preserveExistingScheduleModes: false,
    toggleScheduleAccountAt: vi.fn(() => true),
    sessionId: undefined,
    ...extra,
  }
  const ctx = new Proxy(given, {
    get(target, key: string) {
      if (key in target) return target[key]
      return (target[key] = vi.fn())
    },
  }) as unknown as ComposerScheduleControlsStage
  const view = renderHook(() => useComposerChannels(ctx), { wrapper: IntlWrapper })
  const update = (next: Record<string, unknown>) => {
    Object.assign(given, next)
    view.rerender()
  }
  return { view, given, update }
}

describe("useComposerChannels", () => {
  test("The footer's time moves planned deliveries and new channels, never a cancelled or failed one", () => {
    const selected = new Set(["x", "bsky", "threads"])
    const { view, given } = render({
      selectedScheduleAccounts: selected,
      postConnectionIds: selected,
      existingRows: { x: row("x", "cancelled"), bsky: row("bsky", "pending"), threads: row("threads", "failed") },
      schedules: { x: at, bsky: at, threads: at },
    })
    expect(view.result.current.editableTimeIds).toEqual(["bsky"])

    const next = { date: "2030-01-08", time: "09:00" }
    act(() => view.result.current.setSharedTime(next))
    const updater = (given.setSchedules as Mock).mock.calls.at(-1)?.[0] as (prev: Record<string, unknown>) => Record<string, unknown>
    expect(updater({ x: at, bsky: at, threads: at })).toEqual({ x: at, bsky: next, threads: at })
  })

  test("A channel leaving the post (a confirmed cancel too) drops its version; the undo is this opening's", () => {
    const both = new Set(["x", "bsky"])
    const { given, update } = render({
      selectedScheduleAccounts: both,
      postConnectionIds: both,
      contentOverrides: { x: "X version" },
      versionedCopyIds: new Set(["x"]),
      schedules: { x: at, bsky: at },
    })
    // The row action's confirmed cancel takes X out of the selection.
    update({ selectedScheduleAccounts: new Set(["bsky"]), postConnectionIds: new Set(["bsky"]) })
    expect(given.resetContentOverride).toHaveBeenCalledWith("x")
    expect(toast).toHaveBeenCalledWith("@alice's own text was removed with the channel", expect.anything())

    // The composer closes, then the still-visible Undo is clicked: nothing comes back.
    update({ open: false, selectedScheduleAccounts: new Set(), postConnectionIds: new Set(), contentOverrides: {} })
    const setSelected = given.setSelectedScheduleAccounts as Mock
    setSelected.mockClear()
    ;(given.setContentOverrides as Mock).mockClear()
    act(() => fireToastAction(toast as unknown as Mock))
    expect(setSelected).not.toHaveBeenCalled()
    expect(given.setContentOverrides).not.toHaveBeenCalled()
  })

  test("The undo, in the same opening, brings the channel and its text back", () => {
    const both = new Set(["x", "bsky"])
    const { given, update } = render({
      selectedScheduleAccounts: both,
      postConnectionIds: both,
      contentOverrides: { x: "X version" },
      versionedCopyIds: new Set(["x"]),
      schedules: { x: at, bsky: at },
    })
    update({ selectedScheduleAccounts: new Set(["bsky"]), postConnectionIds: new Set(["bsky"]) })
    act(() => fireToastAction(toast as unknown as Mock))
    const restored = (given.setContentOverrides as Mock).mock.calls.at(-1)?.[0] as (prev: Record<string, string>) => Record<string, string>
    expect(restored({})).toEqual({ x: "X version" })
  })

  test("A channel ticked again in this opening comes back at its own time while each channel has one", () => {
    const own = { date: "2030-01-07", time: "19:30" }
    const both = new Set(["x", "bsky"])
    const { view, given, update } = render({
      selectedScheduleAccounts: both,
      postConnectionIds: both,
      perChannelTimes: true,
      schedules: { x: own, bsky: { date: "2030-01-07", time: "20:15" } },
    })
    update({ selectedScheduleAccounts: new Set(["bsky"]), postConnectionIds: new Set(["bsky"]) })

    act(() => view.result.current.toggleChannel("x"))
    expect(given.toggleScheduleAccountAt).toHaveBeenLastCalledWith("x", own)

    // One time for every channel: it joins at the footer's.
    update({ perChannelTimes: false, schedules: { bsky: at } })
    act(() => view.result.current.toggleChannel("x"))
    expect(given.toggleScheduleAccountAt).toHaveBeenLastCalledWith("x", at)
  })

  test("A post never takes a 21st channel, one by one or by Select all", () => {
    const twenty = new Set(Array.from({ length: 20 }, (_, index) => `c${index}`))
    const { view, given } = render({ selectedScheduleAccounts: twenty, postConnectionIds: twenty })
    act(() => view.result.current.toggleChannel("x"))
    expect(given.toggleScheduleAccountAt).not.toHaveBeenCalled()
    expect(toast.error).toHaveBeenCalledWith("A post can go to up to 20 channels")

    act(() => view.result.current.selectChannels(["x", "bsky"]))
    expect(given.setSelectedScheduleAccounts).not.toHaveBeenCalled()
  })

  test("A Studio post (the editor on a chat card) takes a draft's 10 channels, not 20", () => {
    const ten = new Set(Array.from({ length: 10 }, (_, index) => `c${index}`))
    const { view, given } = render({ sessionId: "studio-session", selectedScheduleAccounts: ten, postConnectionIds: ten })
    expect(view.result.current.maxChannels).toBe(10)
    act(() => view.result.current.toggleChannel("x"))
    expect(given.toggleScheduleAccountAt).not.toHaveBeenCalled()
    expect(toast.error).toHaveBeenCalledWith("A post can go to up to 10 channels")

    const eight = new Set(Array.from({ length: 8 }, (_, index) => `c${index}`))
    const studio = render({ sessionId: "studio-session", selectedScheduleAccounts: eight, postConnectionIds: eight })
    act(() => studio.view.result.current.selectChannels(["x", "bsky", "late"]))
    const setter = studio.given.setSelectedScheduleAccounts as Mock
    expect((setter.mock.calls[0][0] as (previous: Set<string>) => Set<string>)(eight).size).toBe(10)
  })

  test("Select all fills the free slots up to the cap, in list order", () => {
    const eighteen = new Set(Array.from({ length: 18 }, (_, index) => `c${index}`))
    const { view, given } = render({ selectedScheduleAccounts: eighteen, postConnectionIds: eighteen })
    act(() => view.result.current.selectChannels(["c0", "x", "bsky", "late"]))
    const setter = given.setSelectedScheduleAccounts as Mock
    expect(setter).toHaveBeenCalledTimes(1)
    const next = (setter.mock.calls[0][0] as (previous: Set<string>) => Set<string>)(eighteen)
    expect(next.size).toBe(20)
    expect(next.has("x") && next.has("bsky")).toBe(true)
    expect(next.has("late")).toBe(false)
    expect(toast.error).not.toHaveBeenCalled()
  })

  test("R2-13: a channel leaving the post takes its own first comment; the undo brings it back", () => {
    const both = new Set(["x", "bsky"])
    const { given, update } = render({
      selectedScheduleAccounts: both,
      postConnectionIds: both,
      commentOverrides: { x: "X's own comment" },
      schedules: { x: at, bsky: at },
    })
    update({ selectedScheduleAccounts: new Set(["bsky"]), postConnectionIds: new Set(["bsky"]) })
    expect(given.setCommentOverride).toHaveBeenCalledWith("x", undefined)
    expect(given.resetContentOverride).not.toHaveBeenCalled()
    expect(toast).toHaveBeenCalledWith("@alice's own first comment was removed with the channel", expect.anything())

    act(() => fireToastAction(toast as unknown as Mock))
    expect(given.setCommentOverride).toHaveBeenLastCalledWith("x", "X's own comment")
  })

  test("R2-15: the undo never makes a 21st channel", () => {
    const both = new Set(["x", "bsky"])
    const { given, update } = render({
      selectedScheduleAccounts: both,
      postConnectionIds: both,
      contentOverrides: { x: "X version" },
      versionedCopyIds: new Set(["x"]),
      schedules: { x: at, bsky: at },
    })
    update({ selectedScheduleAccounts: new Set(["bsky"]), postConnectionIds: new Set(["bsky"]) })
    // Twenty other channels were ticked before the undo.
    const twenty = new Set(["bsky", ...Array.from({ length: 19 }, (_, index) => `c${index}`)])
    update({ selectedScheduleAccounts: twenty, postConnectionIds: twenty })
    const setSelected = given.setSelectedScheduleAccounts as Mock
    setSelected.mockClear()
    act(() => fireToastAction(toast as unknown as Mock))
    expect(setSelected).not.toHaveBeenCalled()
    expect(toast.error).toHaveBeenCalledWith("Remove a channel first: a post can go to up to 20 channels")
  })

  test("A published channel stays: its untick is refused wherever it comes from", () => {
    const selected = new Set(["x"])
    const { view, given } = render({
      selectedScheduleAccounts: selected,
      postConnectionIds: selected,
      existingRows: { x: row("x", "published") },
    })
    expect(view.result.current.isChannelLocked("x")).toBe(true)
    act(() => view.result.current.toggleChannel("x"))
    expect(given.toggleScheduleAccountAt).not.toHaveBeenCalled()
  })

  test("a published channel given a new time goes out again; its untick puts its own time back", () => {
    const selected = new Set(["x"])
    const published = row("x", "published")
    const setSchedules = vi.fn()
    const { view, update } = render({
      selectedScheduleAccounts: selected, postConnectionIds: selected, setSchedules,
      existingRows: { x: published }, schedules: { x: isoToSchedule(published.scheduledAt) },
    })
    expect(view.result.current.isChannelSent("x")).toBe(true)
    update({ schedules: { x: { date: "2030-02-01", time: "09:00" } } })
    expect(view.result.current.isChannelSent("x")).toBe(false)
    act(() => view.result.current.toggleChannel("x"))
    expect(setSchedules.mock.calls[0][0]({})).toEqual({ x: isoToSchedule(published.scheduledAt) })
  })

  test("A post that went out only by Publish now reads settled; a new channel ticked plans it", () => {
    const sent = { id: "p1", deliveredConnectionIds: ["x", "bsky"], platformDeletedConnectionIds: ["bsky"] }
    const { view, update } = render({
      planResolved: true, initialPost: sent, heldPostAccounts: new Set(["x", "bsky"]),
    })
    expect(view.result.current.nothingToSchedule).toBe(true)
    expect(view.result.current.settledState).toBe("published")
    expect(view.result.current.isChannelLocked("x")).toBe(true)
    expect(view.result.current.channelStateOf(x)).toBe("published")
    // Its copy deleted from the platform by Postory: the channel says so.
    expect(view.result.current.channelStateOf(bsky)).toBe("deleted")

    update({ selectedScheduleAccounts: new Set(["threads"]), postConnectionIds: new Set(["threads"]), schedules: { threads: at } })
    expect(view.result.current.nothingToSchedule).toBe(false)
    expect(view.result.current.editableTimeIds).toEqual(["threads"])
  })
})
