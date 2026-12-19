/** The feed fold a preview mirrors: X folds a long post near 280 weighted, Threads and Bluesky never. */
import { describe, expect, test } from "vitest"

import { networkFold, X_TIMELINE_FOLD } from "@/lib/networkFold"
import { xWeightedLength, xWeightedPrefix } from "@/lib/postLength"

const words = (n: number) => Array.from({ length: n }, (_, i) => `word${i}`).join(" ")

describe("networkFold", () => {
  test("X: a post of up to 280 weighted shows whole", () => {
    expect(networkFold("x", "a".repeat(280))).toBeNull()
    expect(networkFold("x", "short")).toBeNull()
  })

  test("X: a long post folds at a word break within 280 weighted", () => {
    const text = words(120) // ~800 chars
    const fold = networkFold("x", text)!
    expect(fold).not.toBeNull()
    expect(xWeightedLength(fold)).toBeLessThanOrEqual(X_TIMELINE_FOLD)
    expect(xWeightedLength(fold)).toBeGreaterThan(X_TIMELINE_FOLD - 40)
    expect(text.startsWith(fold)).toBe(true)
    expect(text[fold.length]).toBe(" ")
  })

  test("X: weighted counting — CJK weighs 2, so it folds at ~140 characters", () => {
    const fold = networkFold("x", "漢".repeat(300))!
    expect(Array.from(fold).length).toBe(140)
  })

  test("X: a link is never split", () => {
    const text = `${"a".repeat(270)} https://example.com/a/very/long/path/that/goes/on ${"b".repeat(50)}`
    const fold = networkFold("x", text)!
    expect(fold).toBe("a".repeat(270))
  })

  test("Threads and Bluesky show the whole post", () => {
    expect(networkFold("threads", "a ".repeat(400))).toBeNull()
    expect(networkFold("bluesky", "a ".repeat(400))).toBeNull()
    expect(networkFold(null, "a ".repeat(400))).toBeNull()
  })
})

describe("xWeightedPrefix", () => {
  test("keeps whole graphemes and links within the budget", () => {
    expect(xWeightedPrefix("abc", 2)).toBe("ab")
    expect(xWeightedPrefix("a👍🏽b", 2)).toBe("a")
    expect(xWeightedPrefix("a👍🏽b", 3)).toBe("a👍🏽")
    expect(xWeightedPrefix("go example.com now", 25)).toBe("go ")
    expect(xWeightedPrefix("go example.com now", 26)).toBe("go example.com")
  })
})

test("X: a cut on a full stop drops it, so the shown text ends in one …", () => {
  const sentence = "abcdefghijklmnopqrstuvwxyz. " // 28: ten of them are exactly 280
  const fold = networkFold("x", sentence.repeat(20))!
  expect(fold).toBe(sentence.repeat(10).slice(0, -2))
})
