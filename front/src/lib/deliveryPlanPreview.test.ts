/**
 * The composer's preview runs the unsaved post through the same rules the
 * publishers follow (`post_plan.effective_delivery_plan`): a preview that shows
 * a finisher or a comment the account will not send — or hides one it will —
 * misleads the user about what goes out.
 */
import { describe, expect, test } from "vitest"

import type { PublishPrefs } from "@/services/publishPrefs"

import { previewDeliveryPlan } from "./deliveryPlanPreview"

const prefs: PublishPrefs = {
  connection_id: "c1",
  supported: true,
  finisher_enabled: true,
  finisher_text: "Follow for more",
  finisher_delay_seconds: 600,
  finisher_min_parts: 3,
}
const thread = [
  { content: "one", media: [] },
  { content: "two", media: [], delaySeconds: 300 },
  { content: "three", media: [], delaySeconds: null },
]

describe("previewDeliveryPlan", () => {
  test("thread parts keep their waits, then the finisher, then the comment", () => {
    const plan = previewDeliveryPlan({
      platform: "x", parts: thread, isGhost: false, prefs,
      firstComment: "Source: example.com", firstCommentDelaySeconds: 120,
    })
    expect(plan.map((part) => [part.kind, part.content, part.delaySeconds])).toEqual([
      ["thread", "one", null],
      ["thread", "two", 300],
      ["thread", "three", null],
      ["finisher", "Follow for more", 600],
      ["comment", "Source: example.com", 120],
    ])
  })

  test("a reply to a received reply sends its parts only — no finisher, no comment (post_plan's reply rule)", () => {
    const plan = previewDeliveryPlan({
      platform: "x", parts: thread.slice(0, 1), isGhost: false, isReply: true,
      prefs: { ...prefs, finisher_min_parts: 1 },
      firstComment: "Source: example.com", firstCommentDelaySeconds: 120,
    })
    expect(plan.map((part) => part.kind)).toEqual(["thread"])
  })

  test("a thread shorter than the finisher's minimum has no finisher", () => {
    const plan = previewDeliveryPlan({
      platform: "x", parts: thread.slice(0, 2), isGhost: false, prefs,
      firstComment: "", firstCommentDelaySeconds: null,
    })
    expect(plan.map((part) => part.kind)).toEqual(["thread", "thread"])
  })

  test("an account's empty own comment sends no comment there", () => {
    const plan = previewDeliveryPlan({
      platform: "bluesky", parts: thread, isGhost: false, prefs: null,
      firstComment: "Everyone's comment", firstCommentDelaySeconds: null, commentOverride: "",
    })
    expect(plan.some((part) => part.kind === "comment")).toBe(false)
  })

  test("an account's own comment replaces the post's", () => {
    const plan = previewDeliveryPlan({
      platform: "threads", parts: thread, isGhost: false, prefs: null,
      firstComment: "Everyone's comment", firstCommentDelaySeconds: null, commentOverride: "Mine",
    })
    expect(plan.at(-1)).toMatchObject({ kind: "comment", content: "Mine" })
  })

  test("a network without reply chains sends the thread only", () => {
    const plan = previewDeliveryPlan({
      platform: "linkedin", parts: thread, isGhost: false, prefs,
      firstComment: "Comment", firstCommentDelaySeconds: null,
    })
    expect(plan.map((part) => part.kind)).toEqual(["thread", "thread", "thread"])
  })

  test("a ghost post is its first part alone", () => {
    const plan = previewDeliveryPlan({
      platform: "threads", parts: thread, isGhost: true, prefs,
      firstComment: "Comment", firstCommentDelaySeconds: null,
    })
    expect(plan).toHaveLength(1)
  })
})
