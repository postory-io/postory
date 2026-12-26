/**
 * Both values are persisted on the post and sent to the network as they are:
 * `.` and `&` break Threads' tag routes, and X rejects a community post whose
 * community_id is not the bare numeric id — users paste the URL from the
 * address bar.
 */
import { describe, expect, test } from "vitest"

import { extractCommunityId, sanitizeTopic } from "./topicAndCommunity"

describe("sanitizeTopic", () => {
  test("characters that break the tag routes are stripped", () => {
    expect(sanitizeTopic("a.b&c")).toBe("abc")
  })

  test("a topic is capped at 50 characters", () => {
    expect(sanitizeTopic("x".repeat(60))).toHaveLength(50)
  })
})

describe("extractCommunityId", () => {
  test("a pasted community URL gives the bare numeric id the API expects", () => {
    expect(extractCommunityId("https://x.com/i/communities/1234567890")).toBe("1234567890")
  })

  test("a bare id is passed through untouched", () => {
    expect(extractCommunityId(" 1234567890 ")).toBe("1234567890")
  })

  test("unrecognised text is kept instead of being silently dropped", () => {
    // Discarding it would leave the user staring at an empty field with no idea
    // their input was rejected.
    expect(extractCommunityId("not-an-id")).toBe("not-an-id")
  })

  test("input longer than 50 characters is truncated before it reaches the API", () => {
    expect(extractCommunityId("z".repeat(80))).toHaveLength(50)
  })

  test("an emptied field gives nothing, so the post stops targeting a community", () => {
    expect(extractCommunityId("  ")).toBe("")
  })
})
