/**
 * Which accounts an opened post starts with.
 *
 * An AI app's one draft for X + Threads + Bluesky stores the primary account on
 * the post and a `target: true` marker per other account. Opening it must select
 * all of them; every post without markers must open exactly as before.
 */
import { describe, expect, test } from "vitest"

import { makePost } from "@/test/factories"
import type { PerConnectionSettings } from "@/types/post"

import { draftTargetConnectionIds } from "./draftTargets"

const live = [{ id: "x" }, { id: "threads" }, { id: "bluesky" }]

function draft(primary: string | null, settings: Record<string, PerConnectionSettings> = {}, delivered: string[] = []) {
  return makePost({
    id: "p1",
    status: "draft",
    socialConnectionId: primary,
    perConnectionSettings: settings,
    deliveredConnectionIds: delivered,
  })
}

describe("draftTargetConnectionIds", () => {
  test("a draft marked for two more accounts is for all three", () => {
    const post = draft("x", { threads: { target: true }, bluesky: { target: true } })
    expect(draftTargetConnectionIds(post, live)).toEqual(["x", "threads", "bluesky"])
  })

  test("a marker on a disconnected account is ignored", () => {
    const post = draft("x", { threads: { target: true }, gone: { target: true } })
    expect(draftTargetConnectionIds(post, live)).toEqual(["x", "threads"])
  })

  test("a draft whose only other account is gone stays a one-account draft", () => {
    expect(draftTargetConnectionIds(draft("x", { gone: { target: true } }), live)).toEqual([])
  })

  test("a marker on the primary alone is a one-account draft", () => {
    expect(draftTargetConnectionIds(draft("x", { x: { target: true } }), live)).toEqual([])
  })

  test("a draft without markers is for no extra account, versions or not", () => {
    expect(draftTargetConnectionIds(draft("x"), live)).toEqual([])
    const versions = draft("x", { threads: { contentOverride: "t" }, bluesky: { target: false } })
    expect(draftTargetConnectionIds(versions, live)).toEqual([])
  })

  test("delivery history is no marker: where a post went is held by the composer's plan", () => {
    expect(draftTargetConnectionIds(draft("x", {}, ["x", "threads"]), live)).toEqual([])
  })

  test("a draft with no primary is for its marked accounts", () => {
    expect(draftTargetConnectionIds(draft(null, { threads: { target: true }, bluesky: { target: true } }), live))
      .toEqual(["threads", "bluesky"])
  })
})
