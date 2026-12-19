import type { ActionCard, ChatPhoto, ImagePlacement, ImageTurnRequest, ImageTurnTarget } from "@/types/session";

import type { SlideRetry } from "./ImageResultCard";

/** The shapes a request may name (besides "match"): a card's other ratio is what "match" resolved to. */
const ASKABLE_ASPECTS = ["1:1", "4:5", "9:16", "16:9"];

/**
 * The shape to ask for again: the card's, when it is one a request may name; else
 * (a "Like the photo" the server resolved to, say, 4:3) "match" again with photos,
 * else square. The server refuses a resolved ratio (422 `unknown_aspect`).
 */
export function replayAspect(aspect: string | null | undefined, withPhotos: boolean): string {
  if (aspect && ASKABLE_ASPECTS.includes(aspect)) return aspect;
  return withPhotos ? "match" : "1:1";
}

/** Whether a request has a base photo: only a base sets "match", never an example. */
export function hasBase(references: readonly { role?: "example" | null }[]): boolean {
  return references.some((ref) => ref.role !== "example");
}

/** A card's input photo as a request names it: an example keeps its role. */
export function requestReference({ kind, id, role }: { kind: "chat_photo" | "post_media"; id: string; role?: "example" | null }) {
  return { kind, id, ...(role === "example" ? { role } : {}) };
}

/**
 * What an image turn's result card (`kind: "image"`) starts next:
 * its Regenerate and Try again send the same request again — each a new press (a
 * new key); its Edit puts this image in the composer.
 */

/** Every place the card's image is on now (a card of an older answer: the first alone). */
export function placedOnOf(card: ActionCard): ImagePlacement[] {
  return card.placedOn?.length ? card.placedOn : card.placed ? [card.placed] : [];
}

/** The card's image as a chat photo (the viewer's, "Add to post"'s), when it has one. */
export function imageCardPhoto(card: ActionCard): ChatPhoto | null {
  if (!card.chatPhotoId) return null;
  return { id: card.chatPhotoId, n: card.photoN ?? undefined, url: card.generation?.imageUrl ?? null };
}

/**
 * The card's input photos to send again. A post's image this one took the place of
 * is off the post now (the server refuses it): this image, its chat photo, is the
 * base instead — the nearest live copy of what the request started from.
 */
function replayReferences(card: ActionCard): ImageTurnRequest["references"] {
  const gone = card.placed?.replacedMediaId ?? null;
  const out: ImageTurnRequest["references"] = [];
  for (const source of card.references ?? []) {
    const ref = source.kind === "post_media" && source.id === gone
      ? (card.chatPhotoId ? requestReference({ ...source, kind: "chat_photo", id: card.chatPhotoId }) : null)
      : requestReference(source);
    if (ref && !out.some((r) => r.kind === ref.kind && r.id === ref.id)) out.push(ref);
  }
  return out;
}

/** Another model a Regenerate draws with: its id and tiers (an ``AiImageModel``). */
export type RegenerateModel = { id: string; default_resolution: string; resolutions: ReadonlyArray<{ id: string }> };

/**
 * Regenerate: the same request again with a new key, a new version of this image. It stays in the chat — its
 * card's Replace puts it where this one stands; a carousel's slide goes back to its own place.
 * `model`: "Regenerate with" another model — the card's tier when that model has it, else its default.
 */
export function imageCardRegenerateTurn(card: ActionCard, model?: RegenerateModel | null): ImageTurnRequest | null {
  if (!card.prompt || !card.model) return null;
  const references = replayReferences(card);
  const resolution = model && model.id !== card.model
    ? (card.resolution && model.resolutions.some((tier) => tier.id === card.resolution) ? card.resolution : model.default_resolution)
    : card.resolution;
  return {
    prompt: card.prompt,
    model: model?.id ?? card.model,
    aspect: replayAspect(card.aspect, hasBase(references)),
    ...(resolution ? { resolution } : {}),
    references,
    ...(card.carouselId && card.placed
      ? { target: { kind: "post", postId: card.placed.sessionPostId }, replaceMediaId: card.placed.mediaId }
      : { target: { kind: "chat" } }),
    ...(card.chatPhotoId ? { versionOf: card.chatPhotoId } : {}),
    idempotencyKey: crypto.randomUUID(),
    source: "result_regenerate",
  };
}

/** An image its turn could not start: the place it was to go while that is still possible (its post on the board). */
export function imageCardPlannedTarget(card: ActionCard, boardPostIds: readonly string[]): ImageTurnTarget | null {
  const target = card.generation ? null : card.target;
  if (!target) return null;
  if (target.kind === "chat") return { kind: "chat" };
  return boardPostIds.includes(target.sessionPostId) ? { kind: "post", postId: target.sessionPostId } : null;
}

/**
 * Try again (a failed card, or one its turn could not start): the same prompt, model,
 * shape and photos, a new key (a version of the image it was to redraw, still); where `target` says (the planned place, else the chat's
 * rule now) — on the planned post it still takes the place of the image it was to replace.
 * `resolution`: another tier of its model (a refusal's cheaper one the balance covers).
 */
export function imageCardRetryTurn(card: ActionCard, target: ImageTurnTarget, resolution?: string, slide?: SlideRetry): ImageTurnRequest | null {
  if (!card.prompt || !card.model) return null;
  const references = (card.references ?? []).map(requestReference);
  const planned = !card.generation && card.target?.kind === "post" && target.kind === "post" && card.target.sessionPostId === target.postId;
  const replaces = planned && !!card.replaceMediaId;
  // A failed carousel slide on its deck's post: back at its place, still that slide.
  const onDeck = !!slide && target.kind === "post" && target.postId === card.carouselPostId;
  return {
    ...(onDeck && !replaces && slide.beforeMediaId ? { beforeMediaId: slide.beforeMediaId } : {}),
    ...(slide?.slideOf ? { slideOf: slide.slideOf } : {}),
    prompt: card.prompt,
    model: card.model,
    aspect: replayAspect(card.aspect, hasBase(references)),
    ...(resolution ?? card.resolution ? { resolution: resolution ?? card.resolution ?? undefined } : {}),
    references,
    target,
    ...(replaces ? { replaceMediaId: card.replaceMediaId } : {}),
    ...(card.versionOf ? { versionOf: card.versionOf } : {}),
    idempotencyKey: crypto.randomUUID(),
    source: "result_try_again",
  };
}

/**
 * A card in the chat whose image is still being drawn: an image turn's card (`image`),
 * or an offer card whose click is drawing (`image_offer` with a queued or running
 * generation). The chat re-reads itself while one is there and no turn runs (a Stop
 * leaves the draw going: its card must turn into the image without a reload).
 */
export function hasDrawingImage(messages: ReadonlyArray<{ cards?: ActionCard[] | null }> | null | undefined): boolean {
  return drawingImages(messages) > 0;
}

/** How many image cards are still drawing. */
export function drawingImages(messages: ReadonlyArray<{ cards?: ActionCard[] | null }> | null | undefined): number {
  return (messages ?? []).flatMap((message) => message.cards ?? []).filter((card) =>
    (card.kind === "image" || card.kind === "image_offer")
    && (card.generation?.status === "queued" || card.generation?.status === "running")).length;
}
