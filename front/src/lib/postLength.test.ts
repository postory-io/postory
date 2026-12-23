import { describe, expect, it } from "vitest"
import { describeCrossStack, readBackendSource } from "@/test/support/backend"
import { graphemeLength, postLength, xLinks, xWeightedLength } from "./postLength"

// The cases of back/tests/unit/services/test_post_length.py: the same inputs give
// the backend's numbers.
describe("X weighted length", () => {
  it.each([
    // twitter-text's own example: 13 + 3 CJK x2 + space + emoji 2 + space + URL 23.
    ["english text 日本語 😷 https://example.com", 46],
    ["Привіт, світе!", 14], // Cyrillic weighs 1
    ["a…b•c→d—e", 12], // '…' '•' '→' weigh 2; the em dash is in X's light range
    ["👨‍👩‍👧 🇺🇦 1️⃣", 8], // a ZWJ family, a flag and a keycap are one emoji each
    ["http://twitter.com/これは日本語です。example.com中国語", 70],
    ["e.g. i.e. U.S. version 1.2.3", 28], // no link: no TLD
    ["me@x.com", 8], // an email's domain is not a link
  ])("%s → %i", (text, expected) => {
    expect(xWeightedLength(text)).toBe(expected)
  })

  it("finds links with and without a protocol", () => {
    expect(xLinks("postory.io and file.py, not test.mp4")).toEqual(["postory.io", "file.py"])
    const longUrl = "https://postory.io/blog/scheduling-guide?utm_source=a&utm_medium=b"
    expect(xWeightedLength(`Read: ${longUrl}`)).toBe(6 + 23)
    // Trailing punctuation stays outside the link; a balanced paren stays in.
    expect(xLinks("see www.google.com/search?q=1.")).toEqual(["www.google.com/search?q=1"])
    expect(xLinks("https://en.wikipedia.org/wiki/Foo_(bar)).")).toEqual([
      "https://en.wikipedia.org/wiki/Foo_(bar)",
    ])
  })

  it("counts emoji 2 and a long URL 23 (the composer's acceptance texts)", () => {
    expect(postLength("x", "a".repeat(270) + "😀".repeat(6))).toBe(282)
    expect(postLength("x", `https://example.com/${"p".repeat(40)}`)).toBe(23)
  })
})

describe("Threads and Bluesky", () => {
  it("counts Threads in code points and Bluesky in graphemes", () => {
    const text = "👨‍👩‍👧 hi"
    expect(postLength("threads", text)).toBe(Array.from(text).length)
    expect(postLength("bluesky", text)).toBe(4)
    expect(graphemeLength(text)).toBe(4)
    expect(postLength("bluesky", "👍")).toBe(1)
    expect(postLength("threads", "👍")).toBe(1)
  })
})

// Measured in LinkedIn's own composer 11-21; the same cases in
// back/tests/unit/services/test_post_length.py.
describe("LinkedIn", () => {
  const MATH_BOLD_A = "\u{1D400}" // 𝐀
  it.each([
    ["a".repeat(3001), 3001], // "1 character over"
    ["a".repeat(2990) + MATH_BOLD_A.repeat(10), 3010], // "10 over": a styled letter is 2
    ["\u{1F44D}", 2], // 👍
    ["\u{1F468}\u200d\u{1F469}\u200d\u{1F467}", 8], // 3-person family ZWJ emoji
    ["a\nb", 3], // a line break is 1
  ])("counts UTF-16 units (%#)", (text, expected) => {
    expect(postLength("linkedin", text)).toBe(expected)
  })
})

describeCrossStack("Mastodon", () => {
  const cases = JSON.parse(readBackendSource("tests/unit/services/networks/mastodon_length_cases.json")) as {
    text: string; url_chars: number | null; length: number
  }[]
  it.each(cases)("counts $text as the server does", ({ text, url_chars, length }) => {
    expect(postLength("mastodon", text, url_chars)).toBe(length)
  })
})
