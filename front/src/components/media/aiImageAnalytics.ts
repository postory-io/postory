import analytics from "@/lib/analytics"

import type { components } from "@/types/api.generated"

/**
 * Where an AI image was asked from: the dialog's entry point
 * (`ai_image_opened`), its result's Edit or Regenerate, or an offer card's
 * Generate. Sent with the request, so the server's `ai_image_generated` /
 * `ai_image_failed` carry it too.
 */
export type AiImageSource = NonNullable<components["schemas"]["GenerateImageRequest"]["source"]>

/**
 * An AI image ask opened: the composer's image settings or an image
 * put in the composer to edit or make (a result's Edit, a post card's button —
 * `composer`), an offer card's Options (`offer`), or the post dialog (`direct`);
 * from where, with photos already in it or not.
 */
export function captureAiImageOpened(source: AiImageSource, mode: "composer" | "offer" | "direct", photosPrefilled: boolean): void {
  analytics.capture("ai_image_opened", { source, mode, photos_prefilled: photosPrefilled })
}
