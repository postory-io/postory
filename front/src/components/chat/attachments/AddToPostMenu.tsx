"use client"

import * as React from "react"
import { Check, ImagePlus, Loader2, Replace } from "lucide-react"
import { useIntl } from "react-intl"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { postCardMediaMax } from "@/lib/networkLimits"
import { VideoPlus } from "@/components/icons/VideoPlus"
import { cn } from "@/lib/utils"
import { reportClientError } from "@/lib/reportClientError"
import { getPostMedia } from "@/services/media"
import type { ChatPhoto, SessionPost } from "@/types/session"
import { GLASS_MENU_ITEM, GLASS_POPOVER } from "../composer/glass"
import { closedPost, photoFileKey, postLabel, useChatPosts } from "./ChatPostsContext"

/**
 * The photo viewer's (and an image card's) "Add to post…": the chat's posts by their
 * number and first words; a pick copies the photo onto that post's card, which comes
 * into view (the toast's Show brings it there on a phone). Opened, it reads each post's
 * media: a post holding the photo reads "already has it", one with no room "full" —
 * neither can be picked. One post on the board: one "Add to post 1" button — "On post 1"
 * once it holds the photo (`placedOn`: the card's word for where its image is, else read),
 * "Post 1 is full" with no room, neither pressable. A post that holds another
 * version of this image takes it in that one's place ("replaces photo 1"; one post's button
 * reads "Replace on post 1"). A post that went out
 * (published, or deleted from its network) takes it on a new draft copying it: one post's
 * button reads "New draft with this image", a menu item "published · new draft". Waits while
 * the agent's turn runs, and says why when the chat has no post yet. Nothing outside a
 * chat its owner is in (no provider), nor for a photo past its 30 days.
 */
export function AddToPostMenu({ photo, placedOn = NOWHERE, className, iconOnly = false }: {
  photo: ChatPhoto
  placedOn?: readonly string[]
  className?: string
  /** A round icon on the media's corner (a chat card's rail): its words in a tooltip and its name, the menu to its left. */
  iconOnly?: boolean
}) {
  const intl = useIntl()
  const chat = useChatPosts()
  const [adding, setAdding] = React.useState(false)
  // Read when the menu opens: which posts hold this photo already, which hold another version of it, which have no room.
  const [room, setRoom] = React.useState<Record<string, RoomState>>({})
  const [swapped, setSwapped] = React.useState<Record<string, number | null>>({})
  const [menuOpen, setMenuOpen] = React.useState(false)
  const posts = chat?.posts
  const placedMedia = chat?.placedMedia
  const replacesOn = chat?.replacesOn
  const versionsOf = chat?.versionsOf
  const reads = React.useRef(0)
  const readRoom = React.useCallback(async () => {
    if (!posts || !placedMedia || !replacesOn || !versionsOf) return
    const read = ++reads.current
    const key = photoFileKey(photo.id)
    const versions = new Set(versionsOf(photo.id).map(photoFileKey).filter((other) => other !== key))
    const own = placedMedia(photo.id)
    const standing = new Set(replacesOn(photo.id).map((place) => place.mediaId))
    const olds: Record<string, number | null> = {}
    const entries = await Promise.all(posts.map(async (post): Promise<[string, RoomState | null]> => {
      const cardPostId = post.savedDraftId ?? post.dbPostId
      if (!cardPostId) return [post.id, null]
      try {
        const media = (await getPostMedia(cardPostId)).filter((item) => item.status !== "removed")
        const copies = media.map((item) => CHAT_COPY_NAME.exec(item.file_name))
        if (copies.some((copy, i) => copy?.[2] === key || own.has(media[i].id))) return [post.id, "has"]
        const others = copies.filter((copy, i) => (copy && versions.has(copy[2])) || standing.has(media[i].id))
        if (others.length > 0) {
          const numbers = others.flatMap((copy) => (copy ? [Number(copy[1])] : []))
          olds[post.id] = numbers.length > 0 ? Math.max(...numbers) : null
          return [post.id, "swap"]
        }
        const cap = post.contentPlatform ? postCardMediaMax(post.contentPlatform) : null
        return [post.id, cap !== null && media.length >= cap ? "full" : "available"]
      } catch (error) {
        reportClientError("Read chat attachment placement", error)
        return [post.id, "error"]
      }
    }))
    if (read !== reads.current) return
    setSwapped(olds)
    setRoom(Object.fromEntries(entries.filter((entry): entry is [string, RoomState] => entry[1] !== null)))
  }, [posts, placedMedia, replacesOn, versionsOf, photo.id])
  // Session refreshes after post-editor changes carry authoritative cards and posts even when
  // mediaRev is unchanged. Read every target; discard a response overtaken by a newer read.
  React.useEffect(() => {
    if (posts?.length === 1 || menuOpen) void readRoom()
    return () => {
      // eslint-disable-next-line react-hooks/exhaustive-deps -- sequence counter, never a DOM ref
      ++reads.current
    }
  }, [readRoom, posts?.length, menuOpen])
  // A photo with no number yet (an image drawn after its turn was stopped) still goes on: the attach numbers it.
  if (!chat || !photo.url || photo.expired) return null

  const single = chat.posts.length === 1
  // A post that went out takes it on a new draft copying it (the server's attach): never "full" then.
  const closed = (post: SessionPost) => closedPost(post) !== null
  const stateOf = (post: SessionPost): RoomState | undefined => {
    if (closed(post)) return undefined
    // Placement from a card is useful until read; a fresh empty post wins over it.
    const state = room[post.id] ?? (placedOn.includes(post.id) ? "has" : undefined)
    return state === "available" ? undefined : state ?? (post.savedDraftId || post.dbPostId ? "checking" : undefined)
  }
  const oneState = single ? stateOf(chat.posts[0]) : undefined
  const MediaIcon = photo.video ? VideoPlus : ImagePlus
  const retryLabel = intl.formatMessage({ id: "chat.attach.read_failed", defaultMessage: "Couldn't check post media. Try again." })
  const label = oneState === "error"
    ? intl.formatMessage({ id: "chat.attach.check_again", defaultMessage: "Check again" })
    : oneState === "checking"
    ? intl.formatMessage({ id: "chat.attach.checking", defaultMessage: "Checking…" })
    : single && closed(chat.posts[0])
    ? photo.video
      ? intl.formatMessage({ id: "chat.attach.video_new_draft", defaultMessage: "New draft with this video" })
      : intl.formatMessage({ id: "chat.attach.new_draft", defaultMessage: "New draft with this image" })
    : oneState === "swap"
    ? intl.formatMessage({ id: "chat.image.replace_on", defaultMessage: "Replace on {count, plural, one {post {posts}} other {posts {posts}}}" }, { count: 1, posts: "1" })
    : single
    ? intl.formatMessage({ id: "chat.attach.add_to_post_n", defaultMessage: "Add to post {n}" }, { n: 1 })
    : intl.formatMessage({ id: "chat.attach.add_to_post", defaultMessage: "Add to post…" })
  const reason = chat.busy
    ? intl.formatMessage({ id: "chat.attach.wait_for_agent", defaultMessage: "Available when the agent finishes" })
    : chat.posts.length === 0
      ? intl.formatMessage({ id: "chat.attach.no_posts", defaultMessage: "No posts in this chat yet. Ask the agent to write one." })
      : null

  const pick = async (index: number) => {
    setAdding(true)
    try {
      const target = chat.posts[index]
      if (stateOf(target) === "error") { await readRoom(); return }
      if (stateOf(target) === "swap") {
        if (await chat.replace(photo, [target.id])) setRoom((prev) => ({ ...prev, [target.id]: "has" }))
        return
      }
      // A post that went out keeps none: the photo went on a new draft copying it.
      if (await chat.attach(photo, target) && !closedPost(target)) setRoom((prev) => ({ ...prev, [target.id]: "has" }))
    } finally {
      setAdding(false)
    }
  }

  const unavailable = !!reason || adding || oneState === "has" || oneState === "full" || oneState === "checking"
  const text = oneState === "has"
    ? intl.formatMessage({ id: "chat.attach.on_post_n", defaultMessage: "On post {n}" }, { n: 1 })
    : oneState === "full"
      ? intl.formatMessage({ id: "chat.attach.post_n_full", defaultMessage: "Post {n} is full" }, { n: 1 })
      : label
  const trigger = (
    <Button
      type="button"
      variant="outline"
      size={iconOnly ? "icon" : "sm"}
      className={cn("aria-disabled:cursor-default aria-disabled:opacity-50", className)}
      data-state={single ? oneState : undefined}
      disabled={!!reason}
      aria-disabled={unavailable || undefined}
      aria-label={oneState === "error" ? retryLabel : iconOnly ? text : undefined}
      aria-describedby={reason && !chat.busy ? NO_POSTS_LINE_ID : undefined}
      data-testid="chat-photo-add-to-post"
      onPointerDown={unavailable ? (event) => event.preventDefault() : undefined}
      onKeyDown={unavailable ? (event) => { if (event.key !== "Tab") event.preventDefault() } : undefined}
      onClick={(event) => {
        if (unavailable) { event.preventDefault(); return }
        if (single) void pick(0)
      }}
    >
      {adding
        ? <Loader2 className="size-3.5 animate-spin" aria-hidden />
        : oneState === "has" ? <Check className="size-3.5" aria-hidden /> : oneState === "swap" ? <Replace className="size-3.5" aria-hidden /> : <MediaIcon className="size-3.5" aria-hidden />}
      {iconOnly ? null : text}
    </Button>
  )
  // No post yet: the disabled button and the visible line under the row
  // (AddToPostNoPostsLine) — no tooltip popping up as the viewer opens.
  if (reason && !chat.busy) return trigger
  if (reason) {
    return (
      <Tooltip>
        <TooltipTrigger asChild>
          <span className="inline-flex" tabIndex={0} aria-label={`${label} ${reason}`} data-testid="chat-photo-add-to-post-reason">
            {trigger}
          </span>
        </TooltipTrigger>
        <TooltipContent>{reason}</TooltipContent>
      </Tooltip>
    )
  }
  if (single) return (
    <Tooltip open={oneState === "error" || iconOnly ? undefined : false}>
      <TooltipTrigger asChild>{trigger}</TooltipTrigger>
      <TooltipContent side={iconOnly ? "left" : undefined}>{oneState === "error" ? retryLabel : text}</TooltipContent>
    </Tooltip>
  )

  return (
    <DropdownMenu onOpenChange={setMenuOpen}>
      {iconOnly ? (
        <Tooltip>
          <TooltipTrigger asChild>
            <DropdownMenuTrigger asChild>{trigger}</DropdownMenuTrigger>
          </TooltipTrigger>
          <TooltipContent side="left">{text}</TooltipContent>
        </Tooltip>
      ) : (
        <DropdownMenuTrigger asChild>{trigger}</DropdownMenuTrigger>
      )}
      <DropdownMenuContent align="start" side={iconOnly ? "left" : undefined} className={`${GLASS_POPOVER} max-w-[320px] p-1.5`}>
        {chat.posts.map((post, index) => {
          const { number, words } = postLabel(post, index)
          const state = stateOf(post)
          const went = closedPost(post)
          return (
            <DropdownMenuItem key={post.id} disabled={state === "has" || state === "full" || state === "checking"} onSelect={() => void pick(index)} className={GLASS_MENU_ITEM} data-testid="chat-photo-add-to-post-item" data-state={state}>
              <span className="truncate">
                {intl.formatMessage({ id: "chat.attach.post_item", defaultMessage: "Post {n} · {words}" }, { n: number, words })}
              </span>
              {(state || went) && (
                <span className="ml-auto shrink-0 pl-2 text-[11px] text-faint" aria-label={state === "error" ? retryLabel : undefined}>
                  {state === "checking"
                    ? intl.formatMessage({ id: "chat.attach.checking", defaultMessage: "Checking…" })
                    : state === "error"
                    ? intl.formatMessage({ id: "chat.attach.check_again", defaultMessage: "Check again" })
                    : state === "has"
                    ? intl.formatMessage({ id: "chat.attach.post_has_it", defaultMessage: "already has it" })
                    : state === "swap"
                      ? swapped[post.id]
                        ? intl.formatMessage({ id: "chat.attach.post_replaces_n", defaultMessage: "replaces photo {n}" }, { n: swapped[post.id] })
                        : intl.formatMessage({ id: "chat.attach.post_replaces", defaultMessage: "replaces another version" })
                    : state === "full"
                      ? intl.formatMessage({ id: "chat.attach.post_full_short", defaultMessage: "full" })
                      : intl.formatMessage({ id: "chat.attach.post_closed_short", defaultMessage: "{closed, select, deleted {deleted} other {published}} · new draft" }, { closed: went })}
                </span>
              )}
            </DropdownMenuItem>
          )
        })}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

const NO_POSTS_LINE_ID = "chat-photo-add-to-post-no-posts"
const NOWHERE: readonly string[] = []
/** What a post is to this photo: holds it, holds another version of it, has no room. */
type RoomState = "has" | "swap" | "full" | "available" | "error" | "checking"
// A chat photo's copy on a post is named chat-photo-<n>-<key>.<ext> (back: attach.photo_file_name).
const CHAT_COPY_NAME = /^chat-photo-(\d+)-([0-9a-f]{12})\./

/** Whether a post's (or part's) media hold this photo: a copy of it by name, or the media its cards place it as. */
export function holdsPhoto(
  media: ReadonlyArray<{ id: string; file_name: string; status?: string | null }>, photo: ChatPhoto, placed: ReadonlySet<string>,
): boolean {
  return copiedPhotoKeys(media).has(photoFileKey(photo.id))
    || media.some((item) => item.status !== "removed" && placed.has(item.id))
}

/** The chat photos (by `photoFileKey`) whose copies a post's media holds. */
export function copiedPhotoKeys(media: ReadonlyArray<{ file_name: string; status?: string | null }>): Set<string> {
  return new Set(media.filter((item) => item.status !== "removed")
    .flatMap((item) => { const key = CHAT_COPY_NAME.exec(item.file_name)?.[2]; return key ? [key] : [] }))
}

/**
 * The viewer's visible line for an "Add to post…" that has no post to go to: a
 * tooltip alone never reaches a touch screen. A running turn has its own line
 * (Delete's "Available when the agent finishes"), so this one is the no-posts case.
 */
export function AddToPostNoPostsLine({ photo }: { photo: ChatPhoto }) {
  const intl = useIntl()
  const chat = useChatPosts()
  if (!chat || chat.busy || chat.posts.length > 0 || !photo.url || photo.expired) return null
  return (
    <p id={NO_POSTS_LINE_ID} data-testid="chat-photo-add-to-post-no-posts" className="-mt-2 text-xs text-dim">
      {intl.formatMessage({ id: "chat.attach.no_posts", defaultMessage: "No posts in this chat yet. Ask the agent to write one." })}
    </p>
  )
}
