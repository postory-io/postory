/** The composer's image settings: the model the user picked is remembered and kept, a subscription one too. */
import { act, renderHook, waitFor } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { resetAiImageModelsCache } from "@/components/media/useAiImageModels"
import { getAiImageModels } from "@/services/aiImages"

import { useComposerImageSettings } from "./useComposerImageSettings"

vi.mock("@/services/aiImages", () => ({
  MATCH_ASPECT: "match",
  getAiImageModels: vi.fn(async () => ({
    models: [
      { id: "google/gemini-nano-banana-3", label: "Nano Banana 3", price_credits: 14, price_credits_with_photos: 16, max_references: 3, match_aspects: [],
        default_resolution: "1K", resolutions: [{ id: "1K", side: 1024, price_credits: 14, price_credits_with_photos: 16 }] },
      { id: "xai/grok-imagine", label: "Grok Imagine", price_credits: 10, price_credits_with_photos: 10, max_references: 1, match_aspects: [],
        default_resolution: "1K", resolutions: [{ id: "1K", side: 1024, price_credits: 10, price_credits_with_photos: 10 }] },
    ],
    default_model: "google/gemini-nano-banana-3", aspects: ["1:1", "4:5", "16:9"], match_aspects: [], prompt_max: 2000,
  })),
}))

beforeEach(() => {
  localStorage.clear()
  resetAiImageModelsCache()
})

describe("the composer's image model", () => {
  it("never implicitly selects a subscription image, and retains an explicit pick when it disappears", async () => {
    const ordinary = await getAiImageModels();
    vi.mocked(getAiImageModels).mockResolvedValueOnce({ ...ordinary, default_model: "codex-subscription-image",
      models: [{ ...ordinary.models[0], id: "codex-subscription-image" }, ...ordinary.models] });
    const view = renderHook(() => useComposerImageSettings({ source: "composer_start" }));
    await waitFor(() => expect(view.result.current.models).not.toBeNull());
    expect(view.result.current.modelId).toBe("google/gemini-nano-banana-3");
    act(() => view.result.current.setModel("codex-subscription-image"));
    expect(view.result.current.defaults(false).model).toBe("codex-subscription-image");
    view.unmount();
    resetAiImageModelsCache();
    // The pick is remembered; the next composer's catalogue no longer lists it.
    const absent = renderHook(() => useComposerImageSettings({ source: "composer_start" }));
    await waitFor(() => expect(absent.result.current.models).not.toBeNull());
    await waitFor(() => expect(absent.result.current.defaults(false).model).toBe("codex-subscription-image"));
    expect(absent.result.current.model).toBeNull();
  });
})
