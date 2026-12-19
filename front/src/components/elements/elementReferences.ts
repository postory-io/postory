/**
 * The pictures a prompt's `@slug` items put in an image drawn with no agent (a card's Generate,
 * Regenerate, Try again): the server makes each available one a reference after the
 * request's own (`back/app/services/chat_attachments/element_photos.py` `for_image`), each file once.
 */
import type { ElementFile, Element } from "@/types/elements"
import type { ChatPhoto } from "@/types/session"
import type { AttachmentItem } from "@/components/chat/attachments/useChatAttachments"

import { typedElements } from "./elementTokens"

/** A request's own photo: its file's URL when the page knows it. */
export interface OwnReference {
  kind: "chat_photo" | "post_media"
  url?: string | null
}

/** The available pictures of the items `text` names, each file once; a voice's sample is no picture. */
export function elementImagesIn(text: string | null | undefined, items: Element[]): ElementFile[] {
  if (!text) return []
  const byFile = new Map<string, ElementFile>()
  for (const image of typedElements(text, items).flatMap((item) => item.images)) {
    if (image.available && image.mediaType !== "audio" && !byFile.has(image.assetId)) byFile.set(image.assetId, image)
  }
  return [...byFile.values()]
}

/**
 * The live videos of the named items, each file once: what an AI video made from those words follows as its
 * reference (the server's `references.element_videos`) — and leaves out beside a start or end photo.
 */
export function elementVideosOf(items: readonly Element[]): string[] {
  const ids = items.flatMap((item) => item.images.filter((file) => file.available && file.mediaType === "video").map((file) => file.assetId))
  return [...new Set(ids)]
}

/** Whether a chat photo's URL is this Media file's: the original or its safe rendition (library.py `_render_in`). */
export function isFileOf(photoUrl: string | null | undefined, image: ElementFile): boolean {
  return !!photoUrl && !!image.url && (photoUrl === image.url || photoUrl.startsWith(`${image.url}.chat-safe`))
}

/** The bubble's thumbnails of the items a message names while it goes out: none of the photos it already sends. */
export function elementPreviews(items: readonly Element[], photos: readonly ChatPhoto[] = []): ChatPhoto[] {
  const seen = new Set<string>()
  return items.flatMap((item) => item.images.flatMap((image) => {
    if (!image.available || !image.url || seen.has(image.assetId) || photos.some((photo) => isFileOf(photo.url, image))) return []
    seen.add(image.assetId)
    return [{
      id: image.assetId, url: image.url, element: { slug: item.slug, name: item.name }, preview: true,
      // A video's or a voice's sample tile, never an <img> of it.
      ...(image.mediaType === "video" ? { video: true } : image.mediaType === "audio" ? { audio: true, seconds: image.durationSeconds ?? null } : {}),
    }]
  }))
}

/**
 * The composer's tiles of the items the text names: each live file once, in
 * the text's order, none the strip already holds. Only shown — the send carries the `@slug` and the server brings the
 * files as the item's references (element_photos.py, element_refs.py), never as the message's photos.
 */
export function elementTiles(items: readonly Element[], attached: readonly AttachmentItem[] = []): AttachmentItem[] {
  const seen = new Set<string>()
  return items.flatMap((item) => item.images.flatMap((image): AttachmentItem[] => {
    if (!image.available || !image.url || seen.has(image.assetId)) return []
    if (attached.some((tile) => isFileOf(tile.photo?.url ?? tile.previewUrl, image))) return []
    seen.add(image.assetId)
    return [{
      key: `element:${item.slug}:${image.assetId}`, name: item.name, previewUrl: image.url, status: "ready", progress: 100,
      ...(image.mediaType === "video" ? { video: true } : image.mediaType === "audio" ? { audio: true, durationSeconds: image.durationSeconds ?? null } : {}),
      element: { slug: item.slug, name: item.name },
    }]
  }))
}

/**
 * The references the image would be sent with: its own, then the pictures that are none of them.
 * An own photo whose file the page cannot tell may be one: it is counted as such, so a request
 * the server takes is never refused here.
 */
export function referenceCount(own: readonly OwnReference[], images: readonly ElementFile[]): number {
  const unknown = own.filter((ref) => ref.kind === "post_media" || !ref.url).length
  const others = images.filter((image) => !own.some((ref) => isFileOf(ref.url, image)))
  return own.length + Math.max(0, others.length - unknown)
}
