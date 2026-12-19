import type { AiImagePickedPhoto } from "@/components/media/useAiImageForm";
import type { ActionCard, ImageTurnRequest, ImageTurnTarget } from "@/types/session";

import { hasBase, replayAspect, requestReference } from "./imageCardTurns";

/**
 * What a reply's image offer (`kind: "image_offer"`) starts: its
 * Generate sends the image turn with the card's request (contract S3 of
 * chat-image-generation-execution.md), as its Options… changed it — the model, the
 * shape and where (the prompt and photos are the card's). The card
 * itself never generates.
 */

/** What Options… changed on a card; each absent keeps the card's own. */
export interface ImageOfferChoice {
  model?: string;
  aspect?: string;
  /** The tier the chosen model draws (Options… fills it in for the model in force). */
  resolution?: string;
  target?: ImageTurnTarget;
}

/** Where the offer's image goes: its `target`; an older card without one, its post. */
export function imageOfferTarget(card: ActionCard): ImageTurnTarget {
  if (card.target?.kind === "post") return { kind: "post", postId: card.target.sessionPostId };
  if (card.target?.kind === "chat") return { kind: "chat" };
  return card.sessionPostId ? { kind: "post", postId: card.sessionPostId } : { kind: "chat" };
}

const sameTarget = (a: ImageTurnTarget, b: ImageTurnTarget) =>
  a.kind === b.kind && (a.kind === "chat" || (b.kind === "post" && a.postId === b.postId));

/** The offer's input photos as the card shows them; the image it replaces is named by its post. */
export function imageOfferPhotos(card: ActionCard, postIds: readonly string[] = []): AiImagePickedPhoto[] {
  const target = imageOfferTarget(card);
  const replacedOn = target.kind === "post" ? postIds.indexOf(target.postId) + 1 : 0;
  return (card.references ?? []).map((ref) => ({
    ref: requestReference(ref),
    url: ref.url,
    n: ref.n ?? null,
    post: ref.kind === "post_media" && ref.id === card.replaceMediaId && replacedOn > 0 ? replacedOn : null,
  }));
}

/** The media the new image takes the place of: only where the card meant it (its post). */
function replaceOf(card: ActionCard, target: ImageTurnTarget): string | null {
  return target.kind === "post" && sameTarget(target, imageOfferTarget(card)) ? card.replaceMediaId ?? null : null;
}

/** Generate: the card's request (with Options…' choice) as an image turn, a new key per press; none without a model. */
export function imageOfferTurn(card: ActionCard, choice: ImageOfferChoice = {}): ImageTurnRequest | null {
  const model = choice.model ?? card.model;
  if (!card.prompt || !model) return null;
  const target = choice.target ?? imageOfferTarget(card);
  const references = (card.references ?? []).map(requestReference);
  return {
    prompt: card.prompt,
    model,
    aspect: choice.aspect ?? replayAspect(card.aspect, hasBase(references)),
    ...((choice.resolution ?? card.resolution) ? { resolution: choice.resolution ?? card.resolution } : {}),
    references,
    target,
    replaceMediaId: replaceOf(card, target),
    idempotencyKey: crypto.randomUUID(),
    offerId: card.offerId ?? null,
    source: Object.keys(choice).length > 0 ? "offer_options" : "offer_card",
  };
}
