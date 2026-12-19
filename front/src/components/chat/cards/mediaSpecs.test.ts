import { describe, expect, it } from "vitest";

import { mediaSpecs } from "./mediaSpecs";

describe("mediaSpecs", () => {
  it("names a clip by its short side and a picture by its long side, with the nearest common shape", () => {
    expect(mediaSpecs({ width: 1280, height: 720, video: true })).toEqual({ quality: "720p", aspect: "16:9" });
    expect(mediaSpecs({ width: 1080, height: 1920, video: true })).toEqual({ quality: "1080p", aspect: "9:16" });
    expect(mediaSpecs({ width: 864, height: 480, video: true })).toEqual({ quality: "480p", aspect: "16:9" });
    expect(mediaSpecs({ width: 3840, height: 2160, video: true })).toEqual({ quality: "4K", aspect: "16:9" });
    expect(mediaSpecs({ width: 2048, height: 2048 })).toEqual({ quality: "2K", aspect: "1:1" });
    expect(mediaSpecs({ width: 1024, height: 1536 })).toEqual({ quality: "1K", aspect: "2:3" });
    expect(mediaSpecs({ width: 1000, height: 613 }).aspect).toBeNull();
  });

  it("falls back on what the card asked for when the file's size is unknown", () => {
    expect(mediaSpecs({ resolution: "2K", aspect: "4:5" })).toEqual({ quality: "2K", aspect: "4:5" });
    expect(mediaSpecs({ resolution: null, aspect: "match" })).toEqual({ quality: null, aspect: null });
  });
});
