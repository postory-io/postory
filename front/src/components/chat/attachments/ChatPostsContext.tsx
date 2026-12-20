"use client"

import * as React from "react"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import { ApiError } from "@/services/api"
import { attachChatPhotoToPost, replaceWithChatPhoto, type ChatPhotoAttachResult, type ChatPhotoReplaceResult, type ChatPhotoWindow } from "@/services/chatPhotoAttach"
import type { AttachedMedia } from "@/services/mediaLibrary"
import { sharedPartsOf } from "@/lib/accountParts"
import { platformName } from "@/lib/platformNames"
import { studioMutationError } from "@/lib/studioMutationError"
import { placedOnOf } from "../cards/imageCardTurns"
import type { ChatMessage, ChatPhoto, ImagePlacement, SessionPost } from "@/types/session"

/**
 * What a chat photo can be put on, for the photo viewer's "Add to post…" and the
 * post card's "From this chat": the chat's posts and its live photos, whether a
 * turn runs (both wait for it: the server refuses with 409), the one attach (`attachInWindow`: from the
 * Edit Post window), and the swap with another version of the same image (`replace`).
 * Provided by the chat page for its owner; absent (a read-only view), neither shows.
 */
export interface ChatPostsValue {
  posts: SessionPost[]
  photos: ChatPhoto[]
  busy: boolean
  /** Copy `photo` onto `post` (`part`: a thread's part); the server's answer when it went on (or was already there), else null. */
  attach: (photo: ChatPhoto, post: SessionPost, part?: number) => Promise<ChatPhotoAttachResult | null>
  /** Copy `photo` onto the post the Edit Post window edits (`postId`: its board post); the new file, or null with the reason said. */
  attachInWindow: (photo: ChatPhoto, postId: string, window: ChatPhotoWindow) => Promise<AttachedMedia | null>
  /** Put `photo` in place of another version of it, on these posts (none: every one holding one); true when one changed. */
  replace: (photo: ChatPhoto, postIds?: string[]) => Promise<boolean>
  /** Where another version of `photo` stands on the board and it does not: the posts that can still change. */
  replacesOn: (photoId: string) => ImagePlacement[]
  /** The media `photo` is on posts as, whatever their file names (an image drawn right on a post is no copy of it). */
  placedMedia: (photoId: string) => ReadonlySet<string>
  /** The chat photos that are versions of `photo`, its own id among them. */
  versionsOf: (photoId: string) => string[]
  /** The post's card brought into view and flashed; `open`: the posts panel opened first. */
  showPost?: (postId: string, open: boolean) => void
}

/** A chat photo's key in the file name of its copy on a post (`chat-photo-<n>-<key>.<ext>`, written by the server's attach). */
export function photoFileKey(photoId: string): string {
  return photoId.replace(/-/g, "").slice(0, 12)
}

const ChatPostsContext = React.createContext<ChatPostsValue | null>(null)

export function useChatPosts(): ChatPostsValue | null {
  return React.useContext(ChatPostsContext)
}

/** Every photo of the chat that still has a file, by its chat number: sent ones and generated images (an image card's). */
export function livePhotos(messages: ChatMessage[]): ChatPhoto[] {
  const seen = new Map<string, ChatPhoto>()
  for (const message of messages) {
    for (const photo of message.attachments ?? []) {
      // An audio (a video's) is no picture: it never goes on a post.
      if (photo.n && photo.url && !photo.expired && !photo.audio && !seen.has(photo.id)) seen.set(photo.id, photo)
    }
    for (const card of message.cards ?? []) {
      const url = card.generation?.imageUrl
      if (card.kind === "image" && card.chatPhotoId && card.photoN && url && !seen.has(card.chatPhotoId)) {
        seen.set(card.chatPhotoId, { id: card.chatPhotoId, n: card.photoN, url })
      }
      // A made AI video ("Video N") is one of the chat's files too: its own card, or the offer card
      // (a click or the agent's start) that made it.
      const clip = card.kind === "video" || card.kind === "video_offer" ? card.video : null
      if (clip?.chatAttachmentId && clip.videoN && clip.url && !seen.has(clip.chatAttachmentId)) {
        seen.set(clip.chatAttachmentId, { id: clip.chatAttachmentId, n: clip.videoN, url: clip.url, video: true })
      }
    }
  }
  return [...seen.values()].sort((a, b) => (a.n ?? 0) - (b.n ?? 0))
}

/**
 * A post that went out — `published`, or `deleted` from its network since (the board's
 * placement) — takes no new media as it is: a photo for it goes on a new draft copying
 * it (the server's attach). Null for any other post.
 */
export function closedPost(post: SessionPost): "published" | "deleted" | null {
  if (post.placement?.state !== "published") return null
  return post.placement.deleted ? "deleted" : "published"
}

/** A post's place in the list and its first words: "Post 2 · Morning light over…". */
export function postLabel(post: SessionPost, index: number): { number: number; words: string } {
  const text = (sharedPartsOf(post)[0] ?? "").replace(/\s+/g, " ").trim()
  return { number: index + 1, words: text.length > 40 ? `${text.slice(0, 40).trimEnd()}…` : text }
}

/** The line for a refusal of this photo on this post, by its code; null for the shared ones. */
function attachRefusal(err: unknown, formatMessage: ReturnType<typeof useIntl>["formatMessage"], video = false): string | null {
  if (!(err instanceof ApiError)) return null
  switch (err.code) {
    case "chat_photo_post_full":
      if (video) return formatMessage({ id: "chat.attach.video_post_full", defaultMessage: "This post has no room for another video." })
      return formatMessage(
        { id: "chat.attach.post_full", defaultMessage: "{platform} takes {limit, plural, one {# photo} other {# photos}} per post, and this post is full." },
        { platform: String(err.body?.platform ?? ""), limit: Number(err.body?.limit ?? 0) },
      )
    case "chat_photo_not_allowed":
      if (video) return formatMessage({ id: "chat.attach.video_not_allowed", defaultMessage: "This post's network can't take this video with what is already on it." })
      return formatMessage({ id: "chat.attach.not_allowed", defaultMessage: "This post's network can't take this photo with what is already on it." })
    case "chat_photo_unavailable":
      if (video) return formatMessage({ id: "chat.attach.video_unavailable", defaultMessage: "This video is no longer in this chat." })
      return formatMessage({ id: "chat.attach.unavailable", defaultMessage: "This photo is no longer in this chat." })
    case "saved_draft_gone":
      if (video) return formatMessage({ id: "chat.attach.video_post_gone", defaultMessage: "This post's draft was deleted or archived. Add the video to another post." })
      return formatMessage({ id: "chat.attach.post_gone", defaultMessage: "This post's draft was deleted or archived. Add the photo to another post." })
    default:
      return null
  }
}

/** Why a swap left post `number` as it was, by its code. */
function unchangedLine(number: number, code: string, formatMessage: ReturnType<typeof useIntl>["formatMessage"]): string {
  switch (code) {
    case "post_closed":
      return formatMessage({ id: "chat.image.replace_closed", defaultMessage: "Post {n} already went out, so it keeps its image." }, { n: number })
    case "post_gone":
    case "saved_draft_gone":
      return formatMessage({ id: "chat.image.replace_gone", defaultMessage: "Post {n} was deleted or archived." }, { n: number })
    case "no_version":
      return formatMessage({ id: "chat.image.replace_no_version", defaultMessage: "Post {n} no longer has another version of this image." }, { n: number })
    default:
      return formatMessage({ id: "chat.image.replace_failed_post", defaultMessage: "Post {n} couldn't be changed right now." }, { n: number })
  }
}

/** The posts an image stands on, for a line: "1, 2, 3" and how many. */
export function placeNumbers(places: readonly ImagePlacement[]): number[] {
  return [...new Set(places.flatMap((place) => (place.number ? [place.number] : [])))].sort((a, b) => a - b)
}

/** The board after a swap: each changed post's media to re-read (`mediaRev`). */
export function withReplacedPhoto(posts: SessionPost[], result: ChatPhotoReplaceResult): SessionPost[] {
  const changed = new Set(result.posts.filter((post) => post.replaced > 0).map((post) => post.post_id))
  return posts.map((post) => changed.has(post.id) ? { ...post, mediaRev: (post.mediaRev ?? 0) + 1 } : post)
}

/** The board after an attach: the post's new shadow, and its media to re-read (`mediaRev`). */
export function withAttachedPhoto(posts: SessionPost[], postId: string, result: ChatPhotoAttachResult): SessionPost[] {
  // Onto a new draft (the post had gone out): the post stays as it was; the reload brings the draft.
  if (result.new_post_id) return posts
  return posts.map((post) => post.id !== postId ? post : {
    ...post,
    dbPostId: result.db_post_id ?? post.dbPostId,
    mediaRev: (post.mediaRev ?? 0) + (result.added ? 1 : 0),
  })
}

interface ChatPostsProviderProps {
  /** The chat's owner; off (a read-only view), nothing offers to add a photo. */
  enabled: boolean
  sessionId: string
  posts: SessionPost[]
  messages: ChatMessage[]
  busy: boolean
  /** The board post after an attach: its new shadow, its media to re-read (and the chat's
   * image cards, which say where their image is now; the photo's number, when the attach gave it one). */
  onAttached: (postId: string, result: ChatPhotoAttachResult) => void
  /** The board after a swap: its changed posts' media to re-read, and the cards. */
  onReplaced?: (result: ChatPhotoReplaceResult) => void
  /** The post's card brought into view and flashed: at once where it is in view, `open` (the toast's Show) opening the posts first. */
  onShowPost?: (postId: string, open: boolean) => void
  children: React.ReactNode
}

export function ChatPostsProvider({ enabled, sessionId, posts, messages, busy, onAttached, onReplaced, onShowPost, children }: ChatPostsProviderProps) {
  const { formatMessage } = useIntl()
  const itsNetwork = formatMessage({ id: "chat.attach.its_network", defaultMessage: "its network" })
  const photos = React.useMemo(() => livePhotos(messages), [messages])

  const attach = React.useCallback(async (photo: ChatPhoto, post: SessionPost, part?: number) => {
    const index = posts.findIndex((p) => p.id === post.id)
    try {
      const result = await (part ? attachChatPhotoToPost(photo.id, sessionId, post.id, part) : attachChatPhotoToPost(photo.id, sessionId, post.id))
      onAttached(post.id, result)
      // The post had gone out: the photo is on a new draft, the board's last post once the chat reloads.
      const shown = result.new_post_id ?? post.id
      if (!result.new_post_id) onShowPost?.(post.id, false)
      const show = onShowPost
        ? { action: { label: formatMessage({ id: "chat.attach.show_post", defaultMessage: "Show" }), onClick: () => onShowPost(shown, true) } }
        : undefined
      toast.success(result.new_post_id
        ? photo.video ? formatMessage(
          { id: "chat.attach.video_new_draft_made", defaultMessage: "Post {post} {closed, select, deleted {was deleted from {network}} other {is already published}}, so video {photo} went on post {new}, a new draft" },
          { post: index + 1, closed: result.closed ?? "published", network: platformName(post.contentPlatform, itsNetwork), photo: result.photo_n, new: posts.length + 1 },
        ) : formatMessage(
          { id: "chat.attach.new_draft_made", defaultMessage: "Post {post} {closed, select, deleted {was deleted from {network}} other {is already published}}, so photo {photo} went on post {new}, a new draft" },
          { post: index + 1, closed: result.closed ?? "published", network: platformName(post.contentPlatform, itsNetwork), photo: result.photo_n, new: posts.length + 1 },
        )
        : result.added
        ? photo.video
          ? formatMessage(
            { id: "chat.attach.video_added_to_post", defaultMessage: "Video {photo} added to post {post}" },
            { photo: result.photo_n, post: index + 1 },
          )
          : formatMessage(
            { id: "chat.attach.added_to_post", defaultMessage: "Photo {photo} added to post {post}" },
            { photo: result.photo_n, post: index + 1 },
          )
        : photo.video ? formatMessage(
          { id: "chat.attach.video_already_on_post", defaultMessage: "Video {photo} is already on post {post}" },
          { photo: result.photo_n, post: index + 1 },
        ) : formatMessage(
          { id: "chat.attach.already_on_post", defaultMessage: "Photo {photo} is already on post {post}" },
          { photo: result.photo_n, post: index + 1 },
        ), show)
      return result
    } catch (err) {
      toast.error(attachRefusal(err, formatMessage, photo.video) ?? studioMutationError(
        err,
        photo.video
          ? formatMessage({ id: "chat.attach.video_add_failed", defaultMessage: "Couldn't add the video to the post. Try again." })
          : formatMessage({ id: "chat.attach.add_failed", defaultMessage: "Couldn't add the photo to the post. Try again." }),
        formatMessage,
      ))
      return null
    }
  }, [posts, sessionId, onAttached, onShowPost, formatMessage, itsNetwork])

  const attachInWindow = React.useCallback(async (photo: ChatPhoto, postId: string, window: ChatPhotoWindow) => {
    try {
      const result = await attachChatPhotoToPost(photo.id, sessionId, postId, undefined, window)
      // The card behind the window re-reads its media, the chat its image cards.
      onAttached(postId, result)
      return (result.media.find((item) => item.id === result.media_id) as AttachedMedia | undefined) ?? null
    } catch (err) {
      toast.error((err instanceof ApiError && err.code === "saved_draft_gone"
        ? formatMessage({ id: "chat.attach.window_post_gone", defaultMessage: "This post was published, archived or deleted since you opened it, so nothing was added." })
        : attachRefusal(err, formatMessage, photo.video)) ?? studioMutationError(
        err,
        photo.video
          ? formatMessage({ id: "chat.attach.video_add_failed", defaultMessage: "Couldn't add the video to the post. Try again." })
          : formatMessage({ id: "chat.attach.add_failed", defaultMessage: "Couldn't add the photo to the post. Try again." }),
        formatMessage,
      ))
      return null
    }
  }, [sessionId, onAttached, formatMessage])

  const replace = React.useCallback(async (photo: ChatPhoto, postIds?: string[]) => {
    const numberOf = (postId: string) => posts.findIndex((post) => post.id === postId) + 1
    try {
      const result = await replaceWithChatPhoto(photo.id, sessionId, postIds)
      onReplaced?.(result)
      const changed = result.posts.filter((post) => post.replaced > 0)
      const kept = result.posts.filter((post) => post.replaced === 0 && post.code && post.code !== "already_on_post")
      const lines = kept.map((post) => unchangedLine(post.number ?? numberOf(post.post_id), post.code ?? "", formatMessage)).join(" ")
      if (changed.length === 0) {
        // Nothing left to change: the cards are behind, and were just re-read.
        toast(lines || formatMessage({ id: "chat.image.replace_nothing", defaultMessage: "No post has another version of this image now." }))
        return false
      }
      const numbers = changed.map((post) => post.number ?? numberOf(post.post_id)).sort((a, b) => a - b)
      onShowPost?.(changed[0].post_id, false)
      const show = onShowPost
        ? { label: formatMessage({ id: "chat.attach.show_post", defaultMessage: "Show" }), onClick: () => onShowPost(changed[0].post_id, true) }
        : undefined
      const done = formatMessage(
        { id: "chat.image.replaced_done", defaultMessage: "Photo {photo} is now on {count, plural, one {post {posts}} other {posts {posts}}}" },
        { photo: result.photo_n, count: numbers.length, posts: numbers.join(", ") },
      )
      if (lines) toast.warning(done, { description: lines, action: show })
      else toast.success(done, { action: show })
      return true
    } catch (err) {
      const code = err instanceof ApiError ? err.code : undefined
      const only = postIds?.length === 1 ? numberOf(postIds[0]) : 0
      const closed = code === "post_closed" || code === "no_version" || code === "post_gone" || code === "saved_draft_gone"
      toast.error((closed && only > 0 ? unchangedLine(only, code, formatMessage) : null)
        ?? attachRefusal(err, formatMessage, photo.video)
        ?? studioMutationError(
          err,
          formatMessage({ id: "chat.image.replace_failed", defaultMessage: "Couldn't replace the image. Try again." }),
          formatMessage,
        ))
      return false
    }
  }, [posts, sessionId, onReplaced, onShowPost, formatMessage])

  const mediaCards = React.useMemo(() => messages.flatMap((message) => message.cards ?? []), [messages])
  const cards = React.useMemo(() => mediaCards.filter((card) => card.kind === "image"), [mediaCards])
  const replacesOn = React.useCallback(
    (photoId: string) => cards.find((card) => card.chatPhotoId === photoId && (card.replacesOn?.length ?? 0) > 0)?.replacesOn ?? [],
    [cards],
  )
  const placedMedia = React.useCallback(
    (photoId: string) => new Set(mediaCards.flatMap((card) => {
      const places = card.kind === "image" && card.chatPhotoId === photoId ? placedOnOf(card)
        : (card.kind === "video" || card.kind === "video_offer") && card.video?.chatAttachmentId === photoId ? card.video.placedOn : []
      return places.flatMap((place) => place.mediaId ? [place.mediaId] : [])
    })),
    [mediaCards],
  )
  const versionsOf = React.useCallback(
    (photoId: string) => cards.find((card) => card.versions?.includes(photoId))?.versions ?? [photoId],
    [cards],
  )

  const value = React.useMemo(
    () => ({ posts, photos, busy, attach, attachInWindow, replace, replacesOn, placedMedia, versionsOf, showPost: onShowPost }),
    [posts, photos, busy, attach, attachInWindow, replace, replacesOn, placedMedia, versionsOf, onShowPost],
  )
  return <ChatPostsContext.Provider value={enabled ? value : null}>{children}</ChatPostsContext.Provider>
}
