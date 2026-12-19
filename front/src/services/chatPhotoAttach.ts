/**
 * A chat photo onto a post of its chat (`POST /api/chat-attachments/{id}/attach`):
 * the photo viewer's "Add to post…" and the post card's "From this chat" (`part`: a
 * thread's part, 422 `part_out_of_range`). The server copies it onto the card's post (its saved draft, else its shadow, made
 * if none) and answers the post's media. Refusals are coded: 409
 * `generation_in_progress` mid-turn, 422 `chat_photo_post_full` past the network's
 * limit, 409 `saved_draft_gone`, 404 `chat_photo_unavailable`. `window`: the Edit Post window opened from the
 * chat — onto the very post it edits (409 `saved_draft_gone` once it is not the card's, or went out),
 * placed as its library picks are.
 */
import { apiRequest } from "./api"
import type { PartPlacement } from "@/services/media"
import type { components } from "@/types/api.generated"

export type ChatPhotoAttachResult = components["schemas"]["ChatPhotoAttachResponse"]

export type ChatPhotoReplaceResult = components["schemas"]["ChatPhotoReplaceResponse"]

/** Where the Edit Post window puts a photo: the post it edits, and the part (`useThreadComposer.placementFor`). */
export interface ChatPhotoWindow { draftId: string; placement?: PartPlacement }

export async function attachChatPhotoToPost(photoId: string, sessionId: string, postId: string, part?: number, window?: ChatPhotoWindow): Promise<ChatPhotoAttachResult> {
  return apiRequest<ChatPhotoAttachResult>(`/api/chat-attachments/${photoId}/attach`, {
    method: "POST",
    body: {
      session_id: sessionId, post_id: postId, ...(part ? { part } : {}),
      ...(window ? {
        draft_id: window.draftId,
        ...(window.placement?.segmentId ? { segment_id: window.placement.segmentId } : {}),
        ...(window.placement?.unplaced ? { unplaced: true } : {}),
      } : {}),
    },
  })
}

/**
 * A chat photo in place of another version of its image (`…/replace`): on `postIds`, else on every
 * post of the chat holding one. Each post answers with its own `code` when it could not; 409 with the first
 * post's code when none could.
 */
export async function replaceWithChatPhoto(photoId: string, sessionId: string, postIds?: string[]): Promise<ChatPhotoReplaceResult> {
  return apiRequest<ChatPhotoReplaceResult>(`/api/chat-attachments/${photoId}/replace`, {
    method: "POST",
    body: { session_id: sessionId, ...(postIds ? { post_ids: postIds } : {}) },
  })
}
