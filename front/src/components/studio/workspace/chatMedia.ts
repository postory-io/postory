import { isVideoEdit } from "@/components/media/aiVideoText";
import type { ActionCard, ChatMessage, ChatPhoto } from "@/types/session";

/** Where a chat file came from: drawn or made by AI, cut from the user's clips (no AI: a join, a saved frame), or sent by the user. */
export type ChatMediaOrigin = "ai" | "edit" | "upload";

/** One picture or clip of the chat, as the work panel's Media tab shows it. */
export interface ChatMediaItem {
  /** The chat file ("Photo 3" / "Video 5"): what the composer, Add as element and Delete take. */
  photo: ChatPhoto;
  origin: ChatMediaOrigin;
  /** The image or video card that made it (its details, Edit, Write a post); null for a sent file. */
  card: ActionCard | null;
  /** A made clip's still, while its tile has not painted a frame. */
  posterUrl: string | null;
}

/**
 * Every live picture and clip of the chat — sent, drawn, made, joined or cut — newest (highest number) first.
 * Audio, an element's files (the `@word` brought them, the user never added them) and removed files are left out:
 * the same files `livePhotos` offers to posts, with the card that made each.
 */
export function chatMediaItems(messages: readonly ChatMessage[]): ChatMediaItem[] {
  const items = new Map<string, ChatMediaItem>();
  const put = (item: ChatMediaItem) => {
    const known = items.get(item.photo.id);
    // A sent file that a card made is the card's: its details and Edit are there.
    if (!known || (!known.card && item.card)) items.set(item.photo.id, known ? { ...item, photo: { ...known.photo, ...item.photo } } : item);
  };
  for (const message of messages) {
    for (const photo of message.attachments ?? []) {
      if (!photo.n || !photo.url || photo.expired || photo.audio || photo.element || photo.preview) continue;
      put({ photo, origin: "upload", card: null, posterUrl: null });
    }
    for (const card of message.cards ?? []) {
      const url = card.generation?.imageUrl;
      if (card.kind === "image" && card.chatPhotoId && card.photoN && url) {
        put({ photo: { id: card.chatPhotoId, n: card.photoN, url }, origin: "ai", card, posterUrl: null });
      }
      for (const file of card.kind === "media_saved" ? card.savedFiles ?? [] : []) {
        // A video's saved frame (Save frame in the chat): a chat photo, cut from a clip with no AI.
        if (file.chatPhotoId && file.photoN && file.url) {
          put({
            photo: { id: file.chatPhotoId, n: file.photoN, url: file.url, width: file.width, height: file.height },
            origin: "edit", card: null, posterUrl: null,
          });
        }
      }
      const clip = card.kind === "video" || card.kind === "video_offer" ? card.video : null;
      if (clip?.chatAttachmentId && clip.videoN && clip.url) {
        put({
          photo: {
            id: clip.chatAttachmentId, n: clip.videoN, url: clip.url, video: true,
            width: clip.width, height: clip.height, seconds: clip.durationS || null,
          },
          origin: isVideoEdit(clip.model) ? "edit" : "ai",
          card,
          posterUrl: clip.posterUrl ?? null,
        });
      }
    }
  }
  return [...items.values()].sort((a, b) => (b.photo.n ?? 0) - (a.photo.n ?? 0));
}

/** The Media tab's filter. */
export type ChatMediaFilter = "all" | "photos" | "videos";

export function filterChatMedia(items: readonly ChatMediaItem[], filter: ChatMediaFilter): ChatMediaItem[] {
  if (filter === "all") return [...items];
  return items.filter((item) => (filter === "videos") === !!item.photo.video);
}
