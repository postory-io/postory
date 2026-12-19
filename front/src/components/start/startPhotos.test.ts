import { describe, expect, it } from "vitest";

import { stashStartPhotos, takeStartPhotos } from "./startPhotos";

const pick = { id: "a1", file_name: "beach.jpg", url: "https://cdn.test/a1.jpg", media_type: "image" };

describe("startPhotos", () => {
  it("hands the stashed files over once", () => {
    stashStartPhotos([pick]);
    expect(takeStartPhotos()).toEqual([pick]);
    expect(takeStartPhotos()).toEqual([]);
  });

  it("drops a stash older than ten minutes, and anything malformed", () => {
    stashStartPhotos([pick]);
    expect(takeStartPhotos(Date.now() + 11 * 60 * 1000)).toEqual([]);
    window.sessionStorage.setItem("postory.startPhotos", JSON.stringify({ items: [{ id: 1 }, pick], at: Date.now() }));
    expect(takeStartPhotos()).toEqual([pick]);
    window.sessionStorage.setItem("postory.startPhotos", "{not json");
    expect(takeStartPhotos()).toEqual([]);
  });
});
