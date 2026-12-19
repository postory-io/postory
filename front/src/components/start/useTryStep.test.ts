import { describe, expect, it } from "vitest";

import type { AiVideoModels } from "@/services/aiVideos";

import { TRY_STEPS } from "./band/trySteps";
import { videoExample } from "./useTryStep";

const preset = (id: "change" | "upscale" | "video") => TRY_STEPS.find((step) => step.id === id)!.settings!.video!;
const generator = {
  id: "with-reference", takes_reference_photos: true, aspects: ["9:16"],
  defaults: { aspect: "1:1", resolution: "480p", duration: 5, sound: false },
  resolutions: ["480p", "720p"], durations: [5, 15], ui_durations: [5, 15], sound: "optional",
};
const catalogue = {
  default_model: "no-reference",
  models: [{ ...generator, id: "no-reference", takes_reference_photos: false }, generator],
  changers: [{ id: "too-long", min_seconds: 6, max_seconds: 30 }, { id: "editor", min_seconds: 1, max_seconds: 10 }],
  upscalers: [{ id: "other", key: "a", max_seconds: 30 }, { id: "standard", key: "b", max_seconds: 10 }],
  default_upscaler: "b",
} as AiVideoModels;

describe("Try in chat video presets", () => {
  it("uses the editor that accepts the source clip and the catalogue's preferred upscaler", () => {
    expect(videoExample(preset("change"), catalogue)).toEqual({ videoTool: "editor", video: null });
    expect(videoExample(preset("upscale"), catalogue)).toEqual({ videoTool: "standard", video: null });
    expect(videoExample(preset("change"), { ...catalogue, changers: [] })).toBeNull();
    expect(videoExample(preset("upscale"), { ...catalogue, upscalers: [] })).toBeNull();
  });

  it("picks a model that can make the vertical ad from the provided product photo", () => {
    expect(videoExample(preset("video"), catalogue)).toEqual({
      video: { model: "with-reference", choice: { duration: 15, resolution: "720p", aspect: "9:16", sound: true } },
    });
    expect(videoExample(preset("video"), { ...catalogue, models: [] })).toBeNull();
    expect(TRY_STEPS.filter((step) => step.settings?.video).map((step) => step.id).sort()).toEqual(["change", "upscale", "video"]);
  });
});
