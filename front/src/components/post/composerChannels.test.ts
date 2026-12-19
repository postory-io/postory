import { describe, expect, test } from "vitest"

import { makeConnector, publishedScheduledPost, publishingScheduledPost } from "@/test/factories"

import { channelState } from "./composerChannels"

describe("channelState", () => {
  test("a TikTok upload delivered to the user's inbox is its own settled state", () => {
    const connector = makeConnector()
    expect(channelState(connector, publishedScheduledPost({ tiktokInbox: true }))).toBe("tiktok_inbox")
    expect(channelState(connector, publishedScheduledPost())).toBe("published")
    expect(channelState(connector, publishingScheduledPost())).toBe("publishing")
  })
})
