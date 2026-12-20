import type { PostPreview } from "@/types/attachedPost";
import type { ChatMessage, ChatPhoto, SendMessageRequest, SessionDetail } from "@/types/session";

/** A turn the page sent: its text and its own id, which the server echoes on its user message. */
export interface SentTurn {
  content: string;
  clientTurnId?: string;
}

/** A fresh id for a turn (`client_turn_id`, at most 64 characters). */
export function newClientTurnId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") return crypto.randomUUID();
  return `t-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

/**
 * The server's user message for `turn`: by the turn's id when the message carries
 * one (two turns of the same words, or of photos alone, are told apart), else by
 * its text — a message written before turns carried ids.
 */
export function isTurnMessage(message: ChatMessage, turn: SentTurn): boolean {
  if (message.type !== "user") return false;
  return message.clientTurnId ? message.clientTurnId === turn.clientTurnId : message.content === turn.content;
}

/**
 * The agent has shown something for this turn: any message after the turn's own
 * user message (a progress or tool chip, a thought, its text) — the same match
 * that clears the pending bubble.
 */
export function turnHasActivity(messages: SessionDetail["messages"], turn: SentTurn): boolean {
  for (let i = messages.length - 1; i >= 0; i--) {
    if (isTurnMessage(messages[i], turn)) return i < messages.length - 1;
  }
  return false;
}

/** What a turn's request adds for its photos, its documents (`documentIds`, never `attachmentIds`), its saved posts and its id. */
export function turnPhotoFields(
  turn: SentTurn, photos: ChatPhoto[] | undefined, posts?: readonly PostPreview[],
): Pick<SendMessageRequest, "attachmentIds" | "documentIds" | "draftIds" | "clientTurnId"> {
  const media = photos?.filter(photo => !photo.document) ?? [];
  const documents = photos?.filter(photo => photo.document) ?? [];
  return {
    ...(media.length ? { attachmentIds: media.map(photo => photo.id) } : {}),
    ...(documents.length ? { documentIds: documents.map(photo => photo.id) } : {}),
    ...(posts?.length ? { draftIds: posts.map(post => post.id) } : {}),
    ...(turn.clientTurnId ? { clientTurnId: turn.clientTurnId } : {}),
  };
}
