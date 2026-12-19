import { describe, expect, it } from "vitest";

import type { ThreadsPost } from "@/types/connector";
import { buildReplyParentLinks } from "./ConnectorReplyParent";

const parent = (overrides: Partial<ThreadsPost> = {}): ThreadsPost => ({
  id: "parent-1",
  views: 0,
  likes: 0,
  replies: 0,
  reposts: 0,
  quotes: 0,
  author_username: "alice",
  ...overrides,
});

describe("buildReplyParentLinks", () => {
  it("builds X links only on x.com", () => {
    expect(buildReplyParentLinks("x", parent())).toEqual({
      profileHref: "https://x.com/alice",
      parentHref: "https://x.com/alice/status/parent-1",
    });
  });

  it("uses a safe Threads profile fallback when no permalink is available", () => {
    expect(buildReplyParentLinks("threads", parent())).toEqual({
      profileHref: "https://www.threads.com/@alice",
      parentHref: "https://www.threads.com/@alice",
    });
  });

  it("extracts a Bluesky post key from an AT URI", () => {
    expect(
      buildReplyParentLinks(
        "bluesky",
        parent({ id: "", author_username: "did:plc:alice" }),
        "at://did:plc:alice/app.bsky.feed.post/3abc",
      ),
    ).toEqual({
      profileHref: "https://bsky.app/profile/did%3Aplc%3Aalice",
      parentHref: "https://bsky.app/profile/did%3Aplc%3Aalice/post/3abc",
    });
  });

  it("uses an authoritative permalink and never guesses an unknown platform", () => {
    expect(
      buildReplyParentLinks(
        "unknown",
        parent({ permalink: "https://example.test/post/1" }),
      ),
    ).toEqual({ parentHref: "https://example.test/post/1" });
    expect(buildReplyParentLinks("unknown", parent({ permalink: undefined }))).toEqual({});
  });
});
