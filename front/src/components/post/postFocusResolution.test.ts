/**
 * What a `?focus=<id>` alert link does when the post is not on screen.
 *
 * Every branch here is a real alert path: the tab is frozen at alert time, the
 * account filter persists across sessions, and the post can sit past the first
 * page. The old behaviour for all three was to return silently.
 */
import { describe, expect, test } from "vitest"

import { makePost } from "@/test/factories"

import type { ScheduledPost } from "@/types/scheduled-post"

import {
  calendarFocusTarget,
  focusRunGuard,
  isHiddenByAccountFilter,
  resolveFocusAction,
  tabStatusFor,
} from "./postFocusResolution"

const loaded = ["p1", "p2"]

describe("resolveFocusAction", () => {
  test("a post already in the list is just focused", () => {
    const post = makePost({ id: "p2", status: "draft" })
    expect(
      resolveFocusAction({
        post,
        loadedPostIds: loaded,
        statusParam: "draft",
        filterConnectionId: null,
      }),
    ).toEqual({ kind: "focus" })
  })

  test("All holds drafts, scheduled posts and posts that went out; a hand-archived post switches to the Archive", () => {
    const at = (post: ReturnType<typeof makePost>) =>
      resolveFocusAction({ post, loadedPostIds: loaded, statusParam: "all", filterConnectionId: null })
    expect(at(makePost({ id: "d", status: "draft" }))).toEqual({ kind: "prepend" })
    expect(at(makePost({ id: "s", status: "scheduled" }))).toEqual({ kind: "prepend" })
    expect(at(makePost({ id: "o", status: "archived", deliveredConnectionIds: ["conn-a"] }))).toEqual({ kind: "prepend" })
    expect(at(makePost({ id: "h", status: "archived" }))).toEqual({ kind: "switch-status", status: "archived" })
  })

  test("a post on another tab switches tabs — archived included", () => {
    const post = makePost({ id: "p9", status: "archived" })
    expect(
      resolveFocusAction({
        post,
        loadedPostIds: loaded,
        statusParam: "scheduled",
        filterConnectionId: null,
      }),
    ).toEqual({ kind: "switch-status", status: "archived" })
  })

  test("the persisted account filter is dropped before anything else is blamed", () => {
    const post = makePost({ id: "p9", status: "scheduled", socialConnectionId: "conn-a" })
    expect(
      resolveFocusAction({
        post,
        loadedPostIds: loaded,
        statusParam: "scheduled",
        filterConnectionId: "conn-b",
      }),
    ).toEqual({ kind: "clear-account-filter" })
  })

  test("right tab, no filter in the way: the post is pulled in from a later page", () => {
    const post = makePost({ id: "p9", status: "scheduled", socialConnectionId: "conn-a" })
    expect(
      resolveFocusAction({
        post,
        loadedPostIds: loaded,
        statusParam: "scheduled",
        filterConnectionId: "conn-a",
      }),
    ).toEqual({ kind: "prepend" })
  })

  test("the tab switch is decided before the filter, so one hop is never wasted", () => {
    const post = makePost({ id: "p9", status: "archived", socialConnectionId: "conn-a" })
    expect(
      resolveFocusAction({
        post,
        loadedPostIds: loaded,
        statusParam: "draft",
        filterConnectionId: "conn-b",
      }),
    ).toEqual({ kind: "switch-status", status: "archived" })
  })

  test("a reply goes to its account's received replies — no Drafts tab lists it", () => {
    const replyTo = { id: "188", url: "https://x.com/maker_dev/status/188", author: "maker_dev" }
    const post = makePost({ id: "p9", status: "draft", socialConnectionId: "conn-a", replyTo })
    expect(
      resolveFocusAction({ post, loadedPostIds: loaded, statusParam: "draft", filterConnectionId: null }),
    ).toEqual({ kind: "account-data", href: "/accounts/conn-a/data?tab=received_replies" })
    const orphan = makePost({ id: "p9", status: "draft", socialConnectionId: null, replyTo })
    expect(
      resolveFocusAction({ post: orphan, loadedPostIds: loaded, statusParam: "draft", filterConnectionId: null }),
    ).toEqual({ kind: "account-data", href: null })
  })
})

describe("isHiddenByAccountFilter", () => {
  test("an account filter hides the posts of every other account", () => {
    expect(isHiddenByAccountFilter(makePost({ socialConnectionId: "a" }), "b")).toBe(true)
    expect(isHiddenByAccountFilter(makePost({ socialConnectionId: "b" }), "b")).toBe(false)
  })

  test("no filter hides nothing", () => {
    expect(isHiddenByAccountFilter(makePost({ socialConnectionId: "a" }), null)).toBe(false)
  })
})

describe("tabStatusFor", () => {
  test("a status with no tab (session_shadow) falls back to Drafts", () => {
    const shadow = makePost({ status: "session_shadow" as never })
    expect(tabStatusFor(shadow)).toBe("draft")
    expect(tabStatusFor(makePost({ status: "scheduled" }))).toBe("scheduled")
  })
})

describe("focusRunGuard", () => {
  test("a run cancelled mid-await un-marks its id, so the effect's rerun acts on it", () => {
    const ref = { current: "p9" as string | null }
    focusRunGuard(ref, "p9").release()
    expect(ref.current).toBeNull()
  })

  test("a settled run keeps its mark", () => {
    const ref = { current: "p9" as string | null }
    const run = focusRunGuard(ref, "p9")
    run.settle()
    run.release()
    expect(ref.current).toBe("p9")
  })

  test("a newer focus id is never cleared by an older run", () => {
    const ref = { current: "p2" as string | null }
    focusRunGuard(ref, "p9").release()
    expect(ref.current).toBe("p2")
  })
})

describe("the Published tab", () => {
  const at = (post: ReturnType<typeof makePost>, statusParam: "published" | "drafts" | "scheduled") =>
    resolveFocusAction({ post, loadedPostIds: loaded, statusParam: statusParam === "drafts" ? "draft" : statusParam, filterConnectionId: null })

  test("holds a post that went out, settled or not", () => {
    expect(at(makePost({ id: "o", status: "archived", deliveredConnectionIds: ["conn-a"] }), "published")).toEqual({ kind: "prepend" })
    expect(at(makePost({ id: "s", status: "scheduled", deliveredConnectionIds: ["conn-a"] }), "published")).toEqual({ kind: "prepend" })
  })

  test("a post that went out, focused from another tab, opens on Published — a hand-archived one on the Archive", () => {
    expect(at(makePost({ id: "o", status: "archived", deliveredConnectionIds: ["conn-a"] }), "drafts")).toEqual({ kind: "switch-status", status: "published" })
    expect(at(makePost({ id: "h", status: "archived" }), "published")).toEqual({ kind: "switch-status", status: "archived" })
    expect(at(makePost({ id: "d", status: "draft" }), "published")).toEqual({ kind: "switch-status", status: "draft" })
  })
})

describe("calendarFocusTarget", () => {
  const row = (over: Partial<ScheduledPost>) => ({ id: "r", postId: "p", socialConnectionId: "conn-a", scheduledAt: "2026-12-01T10:00:00Z", status: "pending", publishedAt: null, ...over }) as ScheduledPost

  test("a draft sits at its event date, under Drafts, on its own account", () => {
    const post = makePost({ id: "p", status: "draft", eventDate: "2026-12-03T09:00:00Z", socialConnectionId: "conn-a" })
    expect(calendarFocusTarget(post, [], null)).toEqual({ at: new Date("2026-12-03T09:00:00Z"), status: "drafts", connectionIds: ["conn-a"] })
  })

  test("a post goes to its next delivery still to go out, its group's accounts with it", () => {
    const post = makePost({ id: "p", status: "scheduled" })
    const rows = [
      row({ id: "1", status: "published", scheduledAt: "2026-11-20T10:00:00Z" }),
      row({ id: "2", status: "pending", scheduledAt: "2026-12-05T10:00:00Z" }),
      row({ id: "3", status: "pending", scheduledAt: "2026-12-05T10:00:00Z", socialConnectionId: "conn-b" }),
      row({ id: "4", status: "pending", scheduledAt: "2026-12-09T10:00:00Z" }),
    ]
    expect(calendarFocusTarget(post, rows, null)).toEqual({ at: new Date("2026-12-05T10:00:00Z"), status: "scheduled", connectionIds: ["conn-a", "conn-b"] })
  })

  test("else the latest that went out, else the latest that failed", () => {
    const post = makePost({ id: "p", status: "archived" })
    const out = [row({ id: "1", status: "published", scheduledAt: "2026-11-20T10:00:00Z" }), row({ id: "2", status: "published", scheduledAt: "2026-11-22T10:00:00Z" })]
    expect(calendarFocusTarget(post, out, null)).toMatchObject({ at: new Date("2026-11-22T10:00:00Z"), status: "published" })
    expect(calendarFocusTarget(post, [row({ status: "failed" })], null)).toMatchObject({ status: "failed" })
  })

  test("what went out sits when it did, not at its plan: the latest by that", () => {
    const post = makePost({ id: "p", status: "archived" })
    const out = [
      row({ id: "1", status: "published", scheduledAt: "2026-11-20T10:00:00Z", publishedAt: "2026-11-25T10:00:00Z" }),
      row({ id: "2", status: "published", scheduledAt: "2026-11-22T10:00:00Z", publishedAt: "2026-11-19T10:00:00Z", socialConnectionId: "conn-b" }),
    ]
    expect(calendarFocusTarget(post, out, null)).toEqual({ at: new Date("2026-11-25T10:00:00Z"), status: "published", connectionIds: ["conn-a"] })
  })

  test("the filtered account's own delivery wins, so the filter can stay", () => {
    const post = makePost({ id: "p", status: "scheduled" })
    const rows = [row({ id: "1", scheduledAt: "2026-12-01T10:00:00Z" }), row({ id: "2", scheduledAt: "2026-12-04T10:00:00Z", socialConnectionId: "conn-b" })]
    expect(calendarFocusTarget(post, rows, "conn-b")).toEqual({ at: new Date("2026-12-04T10:00:00Z"), status: "scheduled", connectionIds: ["conn-b"] })
  })

  test("an archived post never sent sits at its event date, under the Archive", () => {
    const post = makePost({ id: "p", status: "archived", eventDate: "2026-12-02T09:00:00Z", socialConnectionId: "conn-a", deliveredConnectionIds: [] })
    expect(calendarFocusTarget(post, [], null)).toEqual({ at: new Date("2026-12-02T09:00:00Z"), status: "archived", connectionIds: ["conn-a"] })
  })

  test("a post out by Publish now alone sits where it settled", () => {
    const post = makePost({ id: "p", status: "archived", deliveredConnectionIds: ["conn-a"], updatedAt: "2026-11-25T08:00:00Z" })
    expect(calendarFocusTarget(post, [], null)).toEqual({ at: new Date("2026-11-25T08:00:00Z"), status: "published", connectionIds: ["conn-a"] })
  })
})
