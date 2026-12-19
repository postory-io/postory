import { describe, expect, it } from "vitest"
import type { SessionPost } from "@/types/session"
import { resolveStudioPublishTarget } from "./studioPublishTarget"

const post = {
  id: "p1", post: "Saved copy", parts: null, isThread: false,
  perConnectionSettings: {},
} as SessionPost

describe("fresh Studio publish target", () => {
  it("accepts exactly the persisted version the user confirmed", () => {
    expect(resolveStudioPublishTarget(post, "account", "threads", {
      text: "Saved copy", parts: null,
    })).toEqual({ text: "Saved copy", parts: null, needsReview: false })
  })

  it("requires review when another tab changed the card after confirmation", () => {
    const changed = { ...post, post: "New server copy" }
    expect(resolveStudioPublishTarget(changed, "account", "threads", {
      text: "Saved copy", parts: null,
    }).needsReview).toBe(true)
  })

  it("requires review for a changed account-specific thread part", () => {
    const changed = { ...post, isThread: true, parts: ["First", "Second"],
      perConnectionSettings: { account: { partsOverride: ["First", "New second"] } },
    } as SessionPost
    expect(resolveStudioPublishTarget(changed, "account", "x", {
      text: "First", parts: ["First", "Second"],
    }).needsReview).toBe(true)
  })

  it("requires review for a fresh server version over the destination hard cap", () => {
    const changed = { ...post, post: "a".repeat(301) }
    expect(resolveStudioPublishTarget(changed, "account", "bluesky", {
      text: changed.post, parts: null,
    }).needsReview).toBe(true)
  })

  it("requires review for a part over the free X account's 280", () => {
    const changed = { ...post, isThread: true, parts: ["First", "a".repeat(281)] } as SessionPost
    const expected = { text: "First", parts: changed.parts }
    expect(resolveStudioPublishTarget(changed, "account", "x", expected).needsReview).toBe(false)
    expect(resolveStudioPublishTarget(changed, "account", "x", expected, 280).needsReview).toBe(true)
  })
})
