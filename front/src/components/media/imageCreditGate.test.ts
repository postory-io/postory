import { describe, expect, it } from "vitest"
import type { AiImageModels } from "@/services/aiImages"
import type { ImageTurnRequest } from "@/types/session"
import { knownFreeImageTurn } from "./useAiImageForm"

const models: AiImageModels = {
  models: [{ id: "m", label: "model", price_credits: 0, price_credits_with_photos: 3, max_references: 3,
    match_aspects: [], default_resolution: "1K", resolutions: [
      { id: "1K", side: 1024, price_credits: 0, price_credits_with_photos: 3 },
      { id: "2K", side: 2048, price_credits: 5, price_credits_with_photos: 7 },
    ] }],
  default_model: "m", aspects: ["1:1"], match_aspects: [], prompt_max: 2000,
}
const turn: ImageTurnRequest = { prompt: "a lime", model: "m", aspect: "1:1", references: [],
  target: { kind: "chat" }, idempotencyKey: "key", source: "result_regenerate" }
const ready = { referencesReady: true, elementPhotos: false }

describe("known free image credit hold", () => {
  it("requires known models, tiers and resolved references", () => {
    expect(knownFreeImageTurn(models, turn, ready)).toBe(true)
    expect(knownFreeImageTurn(null, turn, ready)).toBe(false)
    expect(knownFreeImageTurn(models, { ...turn, model: "unknown" }, ready)).toBe(false)
    expect(knownFreeImageTurn(models, { ...turn, resolution: "unknown" }, ready)).toBe(false)
    expect(knownFreeImageTurn(models, turn, undefined)).toBe(false)
    expect(knownFreeImageTurn(models, turn, { ...ready, referencesReady: false })).toBe(false)
  })
  it("uses actual own/brand photos and the chosen resolution", () => {
    expect(knownFreeImageTurn(models, { ...turn, resolution: "2K" }, ready)).toBe(false)
    expect(knownFreeImageTurn(models, { ...turn, references: [{ kind: "chat_photo", id: "photo" }] }, ready)).toBe(false)
    expect(knownFreeImageTurn(models, turn, { ...ready, elementPhotos: true })).toBe(false)
  })
})
