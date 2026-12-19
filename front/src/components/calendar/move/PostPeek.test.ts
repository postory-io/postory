import { describe, expect, it } from "vitest";

import type { PostMedia } from "@/types/post";
import type { CalendarPostItem } from "@/types/calendar";
import type { ScheduledPost } from "@/types/scheduled-post";

import { cardPartsOf, deliveryPartsOf } from "./PostPeek";

const media = (id: string) => ({ id, publicUrl: `https://cdn.test/${id}.png`, mediaType: "image" }) as PostMedia;

describe("deliveryPartsOf", () => {
  it("an approved delivery shows its frozen attachments, one since removed from the draft too", () => {
    const row = {
      postMedia: [media("kept")],
      postSegments: [],
      postParts: ["Draft now"],
      postContent: "Draft now",
      approvedDelivery: {
        parts: [{ content: "Approved copy", mediaIds: ["removed", "kept"], media: [media("removed")] }],
      },
    } as unknown as ScheduledPost;
    const [part] = deliveryPartsOf(row);
    expect(part.content).toBe("Approved copy");
    expect(part.media.map((m) => m.id)).toEqual(["removed", "kept"]);
  });
});

describe("cardPartsOf", () => {
  // The peek's text and media before (or without) its full read: a post with media never reads as having none.
  it("carries the card's media, its kind and size, under the card's excerpt", () => {
    const item = {
      contentPreview: "Reel caption",
      previewMedia: { url: "https://cdn.test/v.mp4", mediaType: "video" },
      media: [
        { url: "https://cdn.test/v.mp4", mediaType: "video", width: 1080, height: 1920 },
        { url: "https://cdn.test/a.gif", mediaType: "image", gif: true },
      ],
    } as unknown as CalendarPostItem;
    const [part] = cardPartsOf(item);
    expect(part.content).toBe("Reel caption");
    expect(part.media.map((m) => [m.publicUrl, m.mediaType, m.mimeType, m.width ?? null])).toEqual([
      ["https://cdn.test/v.mp4", "video", "video/mp4", 1080],
      ["https://cdn.test/a.gif", "image", "image/gif", null],
    ]);
    expect(new Set(part.media.map((m) => m.id)).size).toBe(2);
  });

  it("falls back to the card's thumb, and to no media only when the card has none", () => {
    const thumbOnly = { contentPreview: "x", previewMedia: { url: "https://cdn.test/p.jpg", mediaType: "image" } } as unknown as CalendarPostItem;
    expect(cardPartsOf(thumbOnly)[0].media.map((m) => m.publicUrl)).toEqual(["https://cdn.test/p.jpg"]);
    const none = { contentPreview: "x", previewMedia: null } as unknown as CalendarPostItem;
    expect(cardPartsOf(none)[0].media).toEqual([]);
  });
});
