/**
 * The first asks name only jobs the user's own networks can do (
 * a YouTube-only user was offered replies and "posts for X, Threads,
 * Bluesky or LinkedIn"). Network facts come from the catalog fixture.
 */
import { createIntl } from "react-intl";
import { describe, expect, it } from "vitest";

import { firstAsks } from "./firstAsks";

const intl = createIntl({ locale: "en", onError: () => undefined });
const texts = (platforms: string[]) => firstAsks(intl, platforms).map((ask) => ask.text);

const REPLIES = "Draft answers to my new replies and show them to me first.";

describe("firstAsks", () => {
  it("YouTube only: the video job, nothing it cannot do", () => {
    expect(texts(["youtube"])).toEqual(["Schedule my video to YouTube for tomorrow at 6 PM."]);
  });

  it("Instagram only: a picture post first, then its replies", () => {
    expect(texts(["instagram"])).toEqual([
      "Make an image for Instagram, write the caption and schedule it for tomorrow at 6 PM.",
      REPLIES,
    ]);
  });

  it("text networks are named; one that reads no replies gets no replies ask", () => {
    expect(texts(["x", "threads"])).toEqual([REPLIES, "Draft next week's posts for X and Threads, then schedule them."]);
    expect(texts(["linkedin"])).toEqual(["Draft next week's posts for LinkedIn, then schedule them."]);
  });

  it("a video channel beside a text one gets its job too, once per network", () => {
    expect(texts(["x", "x", "youtube"])).toEqual([
      REPLIES,
      "Draft next week's posts for X, then schedule them.",
      "Schedule my video to YouTube for tomorrow at 6 PM.",
    ]);
  });

  it("no channel: the two general jobs", () => {
    expect(texts([])).toEqual([REPLIES, "Draft next week's posts for my channels, then schedule them."]);
  });
});
