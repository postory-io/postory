"use client"

import { ImageAskPrice } from "@/components/chat/imageMode/imageAskPrice"

import type { ComposerImageSettings } from "./useComposerImageSettings"

/**
 * The line for the image a card's fill asks for (an image's Edit, a post card's Edit with
 * AI or Generate with AI…), before it is sent: the composer's model and tier,
 * with a photo or without (`ImageAskPrice`). Shown while the fill stands — its edit photo still in the strip,
 * or its words unchanged; a fill with its own turn (Regenerate…) has the held chip instead.
 */
export function ImageAskChip({ imageSettings, message, editPhotoId, hasPhotos }: {
  imageSettings: ComposerImageSettings | null | undefined
  message: string
  editPhotoId: string | null
  /** A photo in the strip, or a picture of an element the words name. */
  hasPhotos: boolean
}) {
  const request = imageSettings?.request
  const model = imageSettings?.model ?? null
  if (!request?.ask || request.turn || !model || !imageAskStands(request, message, editPhotoId)) return null
  return <ImageAskPrice model={model} hasPhotos={hasPhotos} resolution={imageSettings?.resolution} />
}

/** The fill still stands: an edit with its photo in the strip, else its words as they were put there. */
export function imageAskStands(
  request: { editing: boolean; text: string | null },
  message: string,
  editPhotoId: string | null,
): boolean {
  if (request.editing) return !!editPhotoId
  return !!request.text && message.trim() === request.text.trim()
}
