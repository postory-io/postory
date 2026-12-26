"use client"

import { FileText, X } from "lucide-react"
import Link from "next/link"
import { useState } from "react"
import { useIntl } from "react-intl"

import { MediaTileVideoFrame } from "@/components/media/MediaTileVideoFrame"
import { AudioTileFace } from "@/components/media/audio"
import { Hint } from "@/components/ui/tooltip"
import { calendarPostUrl } from "@/lib/postsListUrl"
import { cn } from "@/lib/utils"
import type { PostPreview } from "@/types/attachedPost"
import type { AttachedPostsController } from "./useAttachedPosts"

const BADGE = "pointer-events-none absolute left-1 top-1 flex size-[18px] items-center justify-center rounded-full bg-black/65 text-white backdrop-blur-sm"
const FACE = "block size-full cursor-pointer overflow-hidden rounded-xl bg-panel text-left transition-opacity hover:opacity-90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"

/** A post's face on its tile: its first file, else the start of its text. */
function PostFace({ post }: { post: PostPreview }) {
  const intl = useIntl()
  const [broken, setBroken] = useState<string | null>(null)
  if (post.media_url && post.media_type === "video") {
    return <span className="block size-full"><MediaTileVideoFrame url={post.media_url} /></span>
  }
  if (post.media_type === "audio") {
    return <AudioTileFace name={intl.formatMessage({ id: "audio.kind", defaultMessage: "Audio" })} durationSeconds={null} size="mark" />
  }
  if (post.media_url && broken !== post.media_url) {
    // eslint-disable-next-line @next/next/no-img-element -- a post's file from storage, shown as it is
    return <img src={post.media_url} alt="" onError={() => setBroken(post.media_url)} className="size-full object-cover" />
  }
  return (
    <span className="line-clamp-3 px-1.5 pt-6 text-[10px] leading-[12px] text-dim [overflow-wrap:anywhere]">{post.text}</span>
  )
}

/**
 * A post in a message: a tile of a photo's size with the post mark in its corner. In the composer it opens the post
 * in the Calendar (a new tab: the words being typed stay); on a sent message it brings its board card into view.
 */
export function AttachedPostTile({ post, onShow, onRemove, className }: {
  post: PostPreview
  /** Opens its card on the chat's board; absent, the tile links to the post. */
  onShow?: () => void
  onRemove?: () => void
  className?: string
}) {
  const intl = useIntl()
  const words = post.text.length > 60 ? `${post.text.slice(0, 60).trimEnd()}…` : post.text
  const name = words
    ? intl.formatMessage({ id: "chat.attach.post", defaultMessage: "Post: {text}" }, { text: words })
    : intl.formatMessage({ id: "chat.attach.post_no_text", defaultMessage: "Post" })
  const label = intl.formatMessage({ id: "chat.attach.open", defaultMessage: "Open {photo}" }, { photo: name })
  return (
    <li data-testid="chat-attached-post" data-post-id={post.id} className={cn("group/tile relative size-16 shrink-0", className)}>
      <Hint content={name}>
        {onShow ? (
          <button type="button" onClick={onShow} aria-label={label} className={FACE}><PostFace post={post} /></button>
        ) : (
          <Link href={calendarPostUrl(post.id)} prefetch={false} target="_blank" rel="noopener" aria-label={label} className={FACE}><PostFace post={post} /></Link>
        )}
      </Hint>
      <span aria-hidden data-testid="chat-attached-post-badge" className={BADGE}><FileText className="size-3" /></span>
      {onRemove && (
        <button
          type="button"
          onClick={(event) => {
            // By keyboard the focus goes to the attach tile, as a photo's × does: this button goes with its post.
            const tile = event.detail === 0
              ? event.currentTarget.closest("[data-attach-row]")?.querySelector<HTMLElement>("[data-testid=chat-attach]")
              : null
            onRemove()
            tile?.focus()
          }}
          aria-label={intl.formatMessage({ id: "chat.attach.remove_post", defaultMessage: "Remove post" })}
          className="absolute right-1 top-1 flex size-5 cursor-pointer [@media(hover:none)]:size-6 [@media(hover:none)]:after:absolute [@media(hover:none)]:after:-inset-1 items-center justify-center rounded-full bg-black/60 text-white opacity-0 backdrop-blur-sm transition-opacity hover:bg-black/80 focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/80 group-hover/tile:opacity-100 group-focus-within/tile:opacity-100 [@media(hover:none)]:opacity-100"
        >
          <X className="size-3.5" aria-hidden />
        </button>
      )}
    </li>
  )
}

/** The message's posts in the composer, in the attach tile's own row before its photos. */
export function AttachedPostStrip({ posts }: { posts: AttachedPostsController }) {
  if (posts.items.length === 0 && !posts.notice) return null
  return (
    <div className="contents">
      <ul role="list" className="contents">
        {posts.items.map((post) => <AttachedPostTile key={post.id} post={post} onRemove={() => posts.remove(post.id)} />)}
      </ul>
      {posts.notice && <p role="alert" className="basis-full text-xs text-block-text">{posts.notice}</p>}
    </div>
  )
}
