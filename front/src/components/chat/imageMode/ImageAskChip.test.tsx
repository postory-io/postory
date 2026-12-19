/** The price of a card fill's image ask (Edit, Edit with AI, Generate with AI…) before it is sent. */
import { describe, expect, it } from "vitest";

import { renderWithProviders as render, screen } from "@/test/render";
import type { AiImageModel } from "@/services/aiImages";

import { ImageAskChip, imageAskStands } from "./ImageAskChip";
import type { ComposerImageSettings } from "./useComposerImageSettings";

const model = { id: "m", label: "Nano Banana", price_credits: 6, price_credits_with_photos: 8, resolutions: [] } as unknown as AiImageModel;
const settings = (request: Partial<NonNullable<ComposerImageSettings["request"]>> | null) => ({
  model, resolution: null,
  request: request && { nonce: 1, photos: [], text: null, editing: false, turn: null, ask: true, ...request },
}) as unknown as ComposerImageSettings;

describe("ImageAskChip", () => {


  it("an edit stands only while its photo does", () => {
    expect(imageAskStands({ editing: true, text: null }, "brighter", null)).toBe(false);
    expect(imageAskStands({ editing: true, text: null }, "brighter", "p1")).toBe(true);
  });
});
