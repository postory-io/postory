import { describe, expect, it } from "vitest";

import type { AiImageModels } from "@/services/aiImages";

import { apiImageDefault } from "./imageModelSections";

const model = (id: string, plain: number, withPhotos: number) =>
  ({ id, label: id, price_credits: plain, price_credits_with_photos: withPhotos, subscription: null });
const catalogue = (...models: ReturnType<typeof model>[]) =>
  ({ models, default_model: "seedream" }) as unknown as AiImageModels;

describe("the image model nobody picked", () => {
  it("is one the free trial's images may use, a photo added too", () => {
    const models = catalogue(model("flare", 17, 21), model("seedream", 7, 11), model("banana", 7, 7));
    expect(apiImageDefault(models, 8)).toBe("banana");
    expect(apiImageDefault(models)).toBe("seedream");
  });

  it("stays the usual one when it fits, or when nothing does", () => {
    const models = catalogue(model("flare", 17, 21), model("seedream", 7, 11));
    expect(apiImageDefault(models, 11)).toBe("seedream");
    expect(apiImageDefault(models, 2)).toBe("seedream");
    expect(apiImageDefault(null, 8)).toBeNull();
  });
});
