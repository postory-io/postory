/** The start page's first turn handed to the chat it opens: its image settings arrive whole. */
import { beforeEach, describe, expect, it } from "vitest";

import { handOffPendingTurn, hasPendingTurn, setPendingTurn, takePendingTurn } from "./pendingTurn";

describe("pendingTurn", () => {
  beforeEach(() => sessionStorage.clear());

  it("carries the composer's image settings, its resolution tier too, and is taken once", () => {
    setPendingTurn("s1", "an image of a lighthouse", [], { model: "google/gemini-nano-banana-3", aspect: "16:9", aspectPicked: true, resolution: "4K" });
    expect(takePendingTurn("s1")).toEqual({
      content: "an image of a lighthouse", photos: [],
      imageDefaults: { model: "google/gemini-nano-banana-3", aspect: "16:9", aspectPicked: true, resolution: "4K" },
      capture: null, slugs: null,
    });
    expect(takePendingTurn("s1")).toEqual({ content: null, photos: [], imageDefaults: null, capture: null, slugs: null });
  });

  it("carries a source shared from Chrome for its bubble, once", () => {
    const capture = { kind: "selection" as const, url: "https://news.example.org/a", title: "News", text: "A quote." };
    setPendingTurn("s3", "Write a post based on this quote", [], undefined, capture);
    expect(takePendingTurn("s3")).toMatchObject({ content: "Write a post based on this quote", capture });
    expect(takePendingTurn("s3").capture).toBeNull();
  });

  it("carries the slugs its text names for its bubble, once", () => {
    const slugs = { skills: ["hook-first"], elements: ["brand-name"] };
    setPendingTurn("s4", "/hook-first about @brand-name", [], undefined, undefined, slugs);
    expect(takePendingTurn("s4").slugs).toEqual(slugs);
    expect(takePendingTurn("s4").slugs).toBeNull();
    sessionStorage.setItem("pending_slugs_s4", JSON.stringify({ skills: "x", elements: ["a", 1] }));
    expect(takePendingTurn("s4").slugs).toEqual({ skills: [], elements: ["a"] });
  });

  it("carries the start composer's video inputs to the first turn, once", () => {
    const videoDefaults = { model: "m/model", startFrame: { kind: "chat_photo" as const, id: "p1" }, referenceAudios: [{ kind: "library" as const, id: "b1" }] };
    setPendingTurn("s5", "Make a video", [], undefined, undefined, undefined, undefined, videoDefaults);
    expect(takePendingTurn("s5").videoDefaults).toEqual(videoDefaults);
    expect(takePendingTurn("s5")).not.toHaveProperty("videoDefaults");
  });

  it("carries that the Create image window sent it", () => {
    setPendingTurn("s7", "Make an image: a lime", [], { model: "m/model", asked: true });
    expect(takePendingTurn("s7").imageDefaults).toEqual({ model: "m/model", asked: true });
  });

  it("drops a field of the wrong type", () => {
    sessionStorage.setItem("pending_image_defaults_s2", JSON.stringify({ model: 3, aspect: "1:1", aspectPicked: "yes", resolution: ["4K"], asked: "yes" }));
    expect(takePendingTurn("s2").imageDefaults).toEqual({ aspect: "1:1" });
  });

  it("hands a turn to the new tab a post's Create image opens, once, with its post as the source", () => {
    localStorage.clear();
    const capture = { kind: "post" as const, url: "", title: "Your post", text: "Our spring sale starts Monday." };
    setPendingTurn("s6", "An image for this post", [], undefined, capture);
    handOffPendingTurn("s6");
    // This tab keeps nothing: the turn waits for the other tab.
    expect(sessionStorage.getItem("pending_message_s6")).toBeNull();
    expect(hasPendingTurn("s6")).toBe(true);
    expect(takePendingTurn("s6")).toMatchObject({ content: "An image for this post", capture });
    expect(localStorage.getItem("pending_handoff_s6") ?? localStorage.getItem("pending_handoff_s7")).toBeNull();
    expect(takePendingTurn("s6").content).toBeNull();
  });

  it("drops a hand-off older than ten minutes", () => {
    localStorage.clear();
    setPendingTurn("s7", "Late", []);
    handOffPendingTurn("s7");
    const key = Object.keys(localStorage)[0];
    const stored = JSON.parse(localStorage.getItem(key) ?? "{}");
    localStorage.setItem(key, JSON.stringify({ ...stored, at: Date.now() - 11 * 60_000 }));
    expect(takePendingTurn("s7").content).toBeNull();
    expect(localStorage.getItem("pending_handoff_s6") ?? localStorage.getItem("pending_handoff_s7")).toBeNull();
  });
});
