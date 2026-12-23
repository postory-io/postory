/**
 * Opening a post from a card's "Schedule" / "Edit versions" (edit mode +
 * initialScheduleMode, no schedule rows) pre-checks its account under Schedule.
 *
 * A draft for several accounts (markers, a Studio chat's accounts) or
 * a restored multi-account post opens with all of its accounts under Schedule —
 * from every entry point (Drafts, calendar, the Studio card, its header icon) —
 * and none under Publish now. Only an explicit Publish now (`initialPublishNow`:
 * the Studio card's "Publish to N accounts…", the calendar's "Publish — choose
 * accounts") opens them under Publish now.
 */
import { renderHook } from "@testing-library/react"
import { describe, expect, test, vi } from "vitest"

import { makeConnector } from "@/test/factories/connectors"
import { makePost } from "@/test/factories/posts"
import { IntlWrapper } from "@/test/render"
import { isoToSchedule } from "@/components/post/composerScheduleSeed"
import type { ScheduledPost } from "@/types/scheduled-post"
import { seedSchedule } from "@/components/post/composerScheduleSeed"
import type { ComposerMediaStage } from "@/components/post/composerContext"
import type { Post } from "@/types/post"

import { UNRESOLVED } from "./composerPlan"
import { useComposerLifecycle } from "./useComposerLifecycle"

const NO_ROWS: ScheduledPost[] = []

const connectors = [
  makeConnector({ id: "x", platform: "x" }),
  makeConnector({ id: "threads", platform: "threads" }),
  makeConnector({ id: "bluesky", platform: "bluesky" }),
]

function openWith(post: Post, extra: Record<string, unknown> = {}, strict = false) {
  const given: Record<string, unknown> = {
    initialScheduleAll: false,
    initialPublishNow: false,
    open: true,
    connectors,
    initialPost: post,
    initialScheduleMode: true,
    initialScheduledPosts: [],
    initialScheduledPostsPending: false,
    initialScheduledAt: undefined,
    initialActiveConnectionId: undefined,
    isEditMode: true,
    newPostConnectionId: post.socialConnectionId,
    contentOverrides: {},
    isThread: false,
  }
  // The plan's state is real state here: each setter writes what the next render reads.
  const stateful = (name: string, setter: string, initial: unknown) => {
    given[name] = initial
    const fn = vi.fn((arg: unknown) => {
      given[name] = typeof arg === "function" ? (arg as (prev: unknown) => unknown)(given[name]) : arg
    })
    given[setter] = fn
    return fn
  }
  const setSelectedScheduleAccounts = stateful("selectedScheduleAccounts", "setSelectedScheduleAccounts", new Set<string>())
  const setSchedules = stateful("schedules", "setSchedules", {})
  const setSelectedPublishAccounts = stateful("selectedPublishAccounts", "setSelectedPublishAccounts", new Set<string>())
  const setHeldPostAccounts = stateful("heldPostAccounts", "setHeldPostAccounts", new Set<string>())
  stateful("deliveryTime", "setDeliveryTime", { date: "", time: "" })
  stateful("perChannelTimes", "setPerChannelTimes", false)
  stateful("scheduleMode", "setScheduleMode", "auto")
  stateful("preserveExistingScheduleModes", "setPreserveExistingScheduleModes", false)
  stateful("planResolved", "setPlanResolved", true)
  Object.assign(given, extra)
  // Every other setter or ref the hook reads is inert here.
  const ctx = new Proxy(given, {
    get(target, key: string) {
      // The composer's own read of the post's rows (useComposerPlanRows): the
      // rows given, or unresolved while they are "pending".
      if (key === "planRows") {
        return target.initialScheduledPostsPending ? UNRESOLVED : (target.initialScheduledPosts ?? NO_ROWS)
      }
      if (key in target) return target[key]
      if (key.endsWith("Ref")) return (target[key] = { current: null })
      return (target[key] = vi.fn())
    },
  }) as unknown as ComposerMediaStage
  const view = renderHook(() => useComposerLifecycle(ctx), { wrapper: IntlWrapper, reactStrictMode: strict })
  /** The caller's props change (a list loads, the rows are read again). */
  const update = (next: Record<string, unknown>) => {
    Object.assign(given, next)
    view.rerender()
  }
  return { setSelectedScheduleAccounts, setSchedules, setSelectedPublishAccounts, setHeldPostAccounts, given, update }
}

function row(id: string, connectionId: string, scheduledAt: string, status: ScheduledPost["status"] = "pending"): ScheduledPost {
  return {
    id, postId: "p1", socialConnectionId: connectionId, scheduledAt, status, mode: "auto",
  } as ScheduledPost
}

function publishedIds(setSelectedPublishAccounts: ReturnType<typeof vi.fn>): string[] {
  return [...(setSelectedPublishAccounts.mock.calls.at(-1)?.[0] as Set<string>)]
}

function scheduleTimes(setSchedules: ReturnType<typeof vi.fn>): Record<string, unknown> {
  let times: Record<string, unknown> = {}
  for (const [arg] of setSchedules.mock.calls) times = typeof arg === "function" ? arg(times) : arg
  return times
}

const forThree = () => makePost({
  id: "p1",
  status: "draft",
  socialConnectionId: "x",
  perConnectionSettings: { threads: { target: true }, bluesky: { target: true } },
  deliveredConnectionIds: [],
})

function scheduledIds(setSelectedScheduleAccounts: ReturnType<typeof vi.fn>): string[] {
  let selected = new Set<string>()
  for (const [arg] of setSelectedScheduleAccounts.mock.calls) {
    selected = typeof arg === "function" ? arg(selected) : arg
  }
  return [...selected]
}

describe("Pick a time… (initialScheduleAll)", () => {
  test("a draft for three accounts opens all three under Schedule and none under Publish now", () => {
    const post = makePost({
      id: "p9",
      status: "draft",
      socialConnectionId: "x",
      perConnectionSettings: { threads: { target: true }, bluesky: { target: true } },
      deliveredConnectionIds: [],
    })
    const { setSelectedScheduleAccounts, setSchedules, setSelectedPublishAccounts, given } = openWith(post, { initialScheduleAll: true })
    expect(given.setWhenOpen).toHaveBeenCalledWith(true)
    expect(scheduledIds(setSelectedScheduleAccounts).sort()).toEqual(["bluesky", "threads", "x"])
    expect(setSchedules).toHaveBeenCalled()
    const published = setSelectedPublishAccounts.mock.calls.at(-1)?.[0] as Set<string>
    expect([...published]).toEqual([])
  })
})

describe("Schedule / Edit versions pre-check on open", () => {
  test("a draft for three accounts opens all three under Schedule and none under Publish now", () => {
    const { setSelectedScheduleAccounts, setSchedules, setSelectedPublishAccounts, given } = openWith(forThree())
    expect(given.setWhenOpen).not.toHaveBeenCalled()
    expect(scheduledIds(setSelectedScheduleAccounts).sort()).toEqual(["bluesky", "threads", "x"])
    expect(Object.keys(scheduleTimes(setSchedules)).sort()).toEqual(["bluesky", "threads", "x"])
    expect(publishedIds(setSelectedPublishAccounts)).toEqual([])
  })

  test("opened from Drafts (no schedule intent) it still opens under Schedule, never Publish now", () => {
    const { setSelectedScheduleAccounts, setSelectedPublishAccounts } = openWith(forThree(), { initialScheduleMode: false })
    expect(scheduledIds(setSelectedScheduleAccounts).sort()).toEqual(["bluesky", "threads", "x"])
    expect(publishedIds(setSelectedPublishAccounts)).toEqual([])
  })

  test("a calendar slot puts every account at the clicked time", () => {
    const at = "2030-01-07T10:00:00.000Z"
    const { setSchedules } = openWith(forThree(), { initialScheduleMode: false, initialScheduledAt: at })
    expect(scheduleTimes(setSchedules)).toEqual({ x: seedSchedule(at), threads: seedSchedule(at), bluesky: seedSchedule(at) })
  })

  test("a dated draft puts every account at its own time; an undated one at the default", () => {
    const at = "2030-01-09T10:00:00.000Z"
    const dated = { ...forThree(), eventDate: at, createdAt: "2030-01-01T08:00:00.000Z" }
    expect(scheduleTimes(openWith(dated, { initialScheduleMode: false }).setSchedules))
      .toEqual({ x: seedSchedule(at), threads: seedSchedule(at), bluesky: seedSchedule(at) })
    const undated = { ...forThree(), eventDate: at, createdAt: at }
    expect(scheduleTimes(openWith(undated, { initialScheduleMode: false }).setSchedules).x).not.toEqual(seedSchedule(at))
  })

  test("an explicit Publish now ticks all three as channels; the primary moves them to Publish now at its confirm", () => {
    // The channel row is the one selection: a publish intent changes
    // the footer's primary, never where the accounts open.
    const { setSelectedScheduleAccounts, setSelectedPublishAccounts } = openWith(forThree(), { initialPublishNow: true })
    expect(scheduledIds(setSelectedScheduleAccounts)).toEqual(["x", "threads", "bluesky"])
    expect(publishedIds(setSelectedPublishAccounts)).toEqual([])
  })

  test("a single-account draft still pre-checks its account", () => {
    const post = makePost({ id: "p2", status: "draft", socialConnectionId: "x", deliveredConnectionIds: [] })
    const { setSelectedScheduleAccounts, setSchedules } = openWith(post)
    expect(scheduledIds(setSelectedScheduleAccounts)).toEqual(["x"])
    expect(setSchedules).toHaveBeenCalled()
  })

  test("a marker for an account no longer connected leaves a one-account draft as before", () => {
    const post = makePost({
      id: "p3",
      status: "draft",
      socialConnectionId: "x",
      perConnectionSettings: { gone: { target: true } },
      deliveredConnectionIds: [],
    })
    const { setSelectedScheduleAccounts } = openWith(post)
    expect(scheduledIds(setSelectedScheduleAccounts)).toEqual(["x"])
  })

  test("A restored post that went out by Publish now holds those accounts, nothing ticked to post again", () => {
    const post = makePost({
      id: "p4",
      status: "draft",
      socialConnectionId: "x",
      deliveredConnectionIds: ["x", "threads"],
    })
    const view = openWith(post)
    expect(scheduledIds(view.setSelectedScheduleAccounts)).toEqual([])
    expect(publishedIds(view.setSelectedPublishAccounts)).toEqual([])
    expect([...(view.given.heldPostAccounts as Set<string>)].sort()).toEqual(["threads", "x"])
  })
})

describe("the plan is read once its facts are known (reviews; scenarios: composerPlan.test.ts)", () => {
  const ids = (value: unknown) => [...(value as Set<string>)].sort()

  test("A draft opened before its accounts load ticks them once they arrive; a refetch redoes nothing", () => {
    const view = openWith(forThree(), { connectors: [] })
    expect(ids(view.given.selectedScheduleAccounts)).toEqual([])
    expect(view.given.planResolved).toBe(false)
    view.update({ connectors })
    expect(ids(view.given.selectedScheduleAccounts)).toEqual(["bluesky", "threads", "x"])
    expect(view.given.planResolved).toBe(true)
    // The user unticks Threads; a refetch of the accounts keeps that.
    view.update({ selectedScheduleAccounts: new Set(["x", "bluesky"]) })
    view.update({ connectors: [...connectors] })
    expect(ids(view.given.selectedScheduleAccounts)).toEqual(["bluesky", "x"])
  })

  test("R2-01: a post shown before its rows plans nothing until they come, then holds what went out directly", () => {
    const post = { ...forThree(), deliveredConnectionIds: ["x"] }
    const view = openWith(post, { initialScheduledPosts: undefined, initialScheduledPostsPending: true })
    expect(ids(view.given.selectedScheduleAccounts)).toEqual([])
    expect(view.given.planResolved).toBe(false)
    const rows = [row("r-b", "bluesky", "2030-01-07T10:00:00.000Z"), row("r-t", "threads", "2030-01-07T10:00:00.000Z")]
    view.update({ initialScheduledPosts: rows, initialScheduledPostsPending: false })
    expect(ids(view.given.selectedScheduleAccounts)).toEqual(["bluesky", "threads"])
    expect(ids(view.given.heldPostAccounts)).toEqual(["x"])
  })

  test("a scheduled post opens with its rows ticked, its effects run twice as in development", () => {
    const rows = [row("r-x", "x", "2030-01-07T10:00:00.000Z"), row("r-b", "bluesky", "2030-01-07T12:00:00.000Z")]
    // The previous opening's channel is still in the state the first render holds.
    const post = { ...forThree(), perConnectionSettings: {} }
    const view = openWith(post, { initialScheduledPosts: rows, selectedScheduleAccounts: new Set(["threads"]) }, true)
    expect(ids(view.given.selectedScheduleAccounts)).toEqual(["bluesky", "x"])
    expect(view.given.perChannelTimes).toBe(true)
  })

  test("The footer's time opens on a row still planned, never a cancelled one", () => {
    const rows = [row("r-x", "x", "2030-01-05T09:00:00.000Z", "cancelled"), row("r-b", "bluesky", "2030-01-07T10:00:00.000Z")]
    const view = openWith(forThree(), { initialScheduledPosts: rows })
    expect(view.given.deliveryTime).toEqual(isoToSchedule("2030-01-07T10:00:00.000Z"))
    expect(view.given.perChannelTimes).toBe(false)
  })
})

describe("a new post from a Studio Plan slot (initialConnectionIds)", () => {
  const at = "2030-01-07T10:00:00.000Z"
  const ids = (value: unknown) => [...(value as Set<string>)].sort()
  const create = (extra: Record<string, unknown>) =>
    openWith(makePost(), { initialPost: undefined, isEditMode: false, initialScheduledAt: at, initialConnectionIds: undefined, ...extra }).given

  test("ticks the slot's channels at its time, never the filter's", () => {
    const given = create({ initialConnectionIds: ["threads", "bluesky"], filterConnectionId: "x" })
    expect(ids(given.selectedScheduleAccounts)).toEqual(["bluesky", "threads"])
    expect(given.schedules).toEqual({ threads: seedSchedule(at), bluesky: seedSchedule(at) })
  })

  test("ticks nothing else when none of them can take a post", () => {
    const given = create({ initialConnectionIds: ["gone"], filterConnectionId: "x" })
    expect(ids(given.selectedScheduleAccounts)).toEqual([])
  })

  test("without it the filter's channel is ticked, as from the Calendar", () => {
    expect(ids(create({ filterConnectionId: "x" }).selectedScheduleAccounts)).toEqual(["x"])
  })
})
