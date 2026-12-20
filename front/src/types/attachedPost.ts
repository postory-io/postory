/** What a post's tile draws: its first file, else the start of its text. */
export interface PostPreview {
  id: string
  text: string
  media_url: string | null
  media_type: "image" | "gif" | "video" | "audio" | null
}

/** One of the user's saved posts as the chat's composer takes it (`GET /api/posts/resolve-link`, `/{id}/attached`). */
export interface AttachedPost extends PostPreview {
  status: string
  /** A draft or a scheduled post: the chat can work on it. Any other stays a plain link in the message. */
  attachable: boolean
}

/** A post a sent message brought. */
export interface SentPost extends PostPreview {
  /** Its card on the chat's board. */
  board_post_id: string | null
}

/** A chat whose board holds a post. */
export interface PostChat {
  id: string
  name: string | null
  updated_at: string
}
