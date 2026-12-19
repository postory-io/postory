import { describe, expect, it } from "vitest";

import type { ChatMessage } from "@/types/session";

import { chatMediaItems, filterChatMedia } from "./chatMedia";

const msg = (part: Partial<ChatMessage>): ChatMessage => ({ type: "agent", content: "", timestamp: "2026-12-06T10:00:00Z", ...part }) as ChatMessage;

describe("chatMediaItems", () => {
  const messages = [
    msg({ type: "user", attachments: [
      { id: "up1", n: 1, url: "https://r2/up1.jpg" },
      { id: "aud", n: 2, url: "https://r2/a.mp3", audio: true },
      { id: "el", n: 3, url: "https://r2/el.jpg", element: { slug: "anna", name: "Anna" } },
      { id: "gone", n: 4, url: null, expired: true },
    ] }),
    msg({ cards: [
      { kind: "image", chatPhotoId: "img5", photoN: 5, generation: { imageUrl: "https://r2/img5.png" } },
      { kind: "video", video: { chatAttachmentId: "vid6", videoN: 6, url: "https://r2/v6.mp4", posterUrl: "https://r2/v6.jpg", model: "m/model", durationS: 8, width: 720, height: 1280 } },
      { kind: "video", video: { chatAttachmentId: "cut7", videoN: 7, url: "https://r2/v7.mp4", posterUrl: null, model: "postory/edit", durationS: 20 } },
      { kind: "video", video: { chatAttachmentId: "del8", videoN: 8, url: null, posterUrl: null, model: "m/model", durationS: 5 } },
    ] as never }),
    // Photo 5 sent again later: still one tile, its card kept.
    msg({ type: "user", attachments: [{ id: "img5", n: 5, url: "https://r2/img5.png" }] }),
  ];

  it("lists live pictures and clips newest first, without audio, element files or removed files", () => {
    const items = chatMediaItems(messages);
    expect(items.map((item) => item.photo.id)).toEqual(["cut7", "vid6", "img5", "up1"]);
  });

  it("keeps the card that made a file and tells where it came from", () => {
    const items = chatMediaItems(messages);
    const byId = Object.fromEntries(items.map((item) => [item.photo.id, item]));
    expect(byId.img5.origin).toBe("ai");
    expect(byId.img5.card?.kind).toBe("image");
    expect(byId.vid6).toMatchObject({ origin: "ai", posterUrl: "https://r2/v6.jpg", photo: { video: true, seconds: 8 } });
    expect(byId.cut7.origin).toBe("edit");
    expect(byId.up1).toMatchObject({ origin: "upload", card: null });
  });

  it("lists a video's frame the agent saved (a media_saved file that is a chat photo), not a connector's file", () => {
    const items = chatMediaItems([msg({ cards: [{ kind: "media_saved", savedFiles: [
      { assetId: "a9", name: "Video 6 frame 0-02.png", mediaType: "image", durationSeconds: null, url: "https://r2/f9.png", chatPhotoId: "fr9", photoN: 9, width: 720, height: 1280 },
      { assetId: "a10", name: "drive.png", mediaType: "image", durationSeconds: null, url: "https://r2/d.png" },
    ] }] as never })]);
    expect(items).toEqual([{ photo: { id: "fr9", n: 9, url: "https://r2/f9.png", width: 720, height: 1280 }, origin: "edit", card: null, posterUrl: null }]);
  });

  it("filters photos and videos", () => {
    const items = chatMediaItems(messages);
    expect(filterChatMedia(items, "videos").map((item) => item.photo.id)).toEqual(["cut7", "vid6"]);
    expect(filterChatMedia(items, "photos").map((item) => item.photo.id)).toEqual(["img5", "up1"]);
  });
});
