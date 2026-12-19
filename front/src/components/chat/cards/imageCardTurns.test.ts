/**
 * An image drawn from a base and an example photo: the card keeps each photo's role,
 * and its Regenerate, Try again and an offer's Generate send it again — the example still an
 * example, "match" only when a base is there.
 */
import { describe, expect, it } from "vitest";

import { transformActionCards } from "@/services/actionCards";

import { imageCardRegenerateTurn, imageCardRetryTurn } from "./imageCardTurns";
import { imageOfferTurn } from "./imageOfferTurns";

const BASE = { kind: "chat_photo" as const, id: "base-7", n: 7, url: "https://cdn.test/7.jpg", role: null };
const EXAMPLE = { kind: "chat_photo" as const, id: "style-8", n: 8, url: "https://cdn.test/8.jpg", role: "example" as const };

function card(kind: "image" | "image_offer", references: object[], aspect = "4:3") {
  const [one] = transformActionCards([{
    kind, prompt: "A meme in the example's format", model: "google/gemini-nano-banana-3", aspect,
    references, target: { kind: "chat" }, generation: kind === "image" ? { id: "g", status: "succeeded" } : null,
  } as never])!;
  return one;
}

describe("example photos on an image card", () => {
  it("keeps the role on the card and sends it again on Regenerate and Try again", () => {
    const made = card("image", [BASE, EXAMPLE]);
    expect(made.references?.map((r) => [r.id, r.role ?? null])).toEqual([["base-7", null], ["style-8", "example"]]);

    const again = imageCardRegenerateTurn(made)!;
    expect(again.references).toEqual([{ kind: "chat_photo", id: "base-7" }, { kind: "chat_photo", id: "style-8", role: "example" }]);
    expect(again.aspect).toBe("match");
    expect(imageCardRetryTurn(made, { kind: "chat" })!.references).toEqual(again.references);
  });

  it("never asks for the example's shape: examples alone replay square", () => {
    const offer = card("image_offer", [EXAMPLE], "match");
    const turn = imageOfferTurn(offer)!;
    expect(turn.references).toEqual([{ kind: "chat_photo", id: "style-8", role: "example" }]);
    expect(turn.aspect).toBe("1:1");
  });
});
