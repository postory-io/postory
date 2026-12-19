"use client"

import * as React from "react"
import { Check } from "lucide-react"
import { useIntl } from "react-intl"
import { Popover, PopoverAnchor, PopoverContent } from "@/components/ui/popover"
import { GLASS_POPOVER } from "../composer/glass"
import { getPostMedia } from "@/services/media"
import { holdsPhoto } from "./AddToPostMenu"
import { useChatPosts } from "./ChatPostsContext"
import { chatPhotoName } from "./chatPhotoLabel"
import { ChatVideoThumb } from "./ChatVideoThumb"
import type { PostMedia } from "@/types/post"
import type { ChatPhoto } from "@/types/session"

interface HeldMedia { id: string; file_name: string; status?: string | null }

/** Whether "From this chat" has anything to offer this post: the chat's own posts hold it and the chat has photos. */
export function useChatPhotoSource(postId: string | undefined) {
  const chat = useChatPosts()
  const post = postId ? chat?.posts.find((p) => p.id === postId) : undefined
  return chat && post && chat.photos.length > 0 ? { busy: chat.busy } : null
}

/**
 * The post card's "From this chat" (its Add media menu opens it): the chat's live
 * photos, small, anchored at `children`; a click copies one onto this post (the card
 * then re-reads its media). A photo the post already holds is marked and can't be picked
 * (read as it opens). Shut while the agent's turn runs. `part`: a thread
 * part's own, marking the photos that part holds and adding to it; the Edit Post window's,
 * its media as the window has it (`whole`: a single post's).
 */
export function ChatPhotoPicker({ postId, part, open, onOpenChange, children }: {
  postId: string
  part?: { media: readonly PostMedia[]; whole?: boolean; pick: (photo: ChatPhoto) => Promise<boolean> }
  open: boolean
  onOpenChange: (open: boolean) => void
  children: React.ReactNode
}) {
  const intl = useIntl()
  const chat = useChatPosts()
  const [adding, setAdding] = React.useState<string | null>(null)
  const post = chat?.posts.find((p) => p.id === postId)
  const setOpen = onOpenChange
  const [readMedia, setReadMedia] = React.useState<readonly HeldMedia[]>([])
  const held: readonly HeldMedia[] = part ? part.media.map((item) => ({ id: item.id, file_name: item.fileName, status: item.status })) : readMedia
  const ofPart = !!part
  const cardPostId = post ? post.savedDraftId ?? post.dbPostId ?? null : null
  React.useEffect(() => {
    if (!open || !cardPostId || ofPart) return
    let live = true
    getPostMedia(cardPostId).then((media) => { if (live) setReadMedia(media) }).catch(() => {})
    return () => { live = false }
  }, [open, cardPostId, post?.mediaRev, ofPart])
  if (!chat || !post || chat.photos.length === 0) return <>{children}</>

  return (
    <Popover open={open && !chat.busy} onOpenChange={onOpenChange}>
      <PopoverAnchor asChild>
        <span className="inline-flex">{children}</span>
      </PopoverAnchor>
      <PopoverContent align="start" className={`${GLASS_POPOVER} w-[264px] p-2`} data-testid="post-card-chat-photos-picker">
        <p className="px-1 pb-2 text-xs text-dim">
          {intl.formatMessage({ id: "chat.attach.from_chat_title", defaultMessage: "Add a photo or video from this chat" })}
        </p>
        <ul className="grid grid-cols-4 gap-1.5">
          {chat.photos.map((photo) => {
            const name = chatPhotoName(photo, intl)
            const has = holdsPhoto(held, photo, chat.placedMedia(photo.id))
            return (
              <li key={photo.id} className="relative aspect-square">
                <button
                  type="button"
                  disabled={adding !== null || has}
                  data-state={has ? "on-post" : undefined}
                  onClick={async () => {
                    setAdding(photo.id)
                    try {
                      if (await (part ? part.pick(photo) : chat.attach(photo, post))) setOpen(false)
                    } finally {
                      setAdding(null)
                    }
                  }}
                  aria-label={has
                    ? part && !part.whole
                      ? intl.formatMessage({ id: "chat.attach.photo_on_part", defaultMessage: "{photo} is on this part" }, { photo: name })
                      : intl.formatMessage({ id: "chat.attach.photo_on_post", defaultMessage: "{photo} is on this post" }, { photo: name })
                    : intl.formatMessage({ id: "chat.attach.add_photo_n", defaultMessage: "Add {photo}" }, { photo: name })}
                  className={`block size-full cursor-pointer overflow-hidden border border-line2 bg-background disabled:opacity-60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${has ? "disabled:cursor-default" : "disabled:cursor-wait"}`}
                >
                  {photo.video
                    ? <ChatVideoThumb url={photo.url ?? ""} compact />
                    // eslint-disable-next-line @next/next/no-img-element -- a chat photo from storage, shown as it is
                    : <img src={photo.url ?? ""} alt={name} loading="lazy" className="size-full object-cover" />}
                </button>
                {has && (
                  <span className="pointer-events-none absolute right-0.5 top-0.5 flex size-4 items-center justify-center rounded-full bg-spot-text text-background" aria-hidden>
                    <Check className="size-3" />
                  </span>
                )}
                <span className={`pointer-events-none absolute bottom-0.5 ${photo.video ? "right-0.5" : "left-0.5"} rounded-[4px] bg-background/90 px-1 font-mono text-[9px] leading-4 text-ink`}>
                  {photo.n}
                </span>
              </li>
            )
          })}
        </ul>
      </PopoverContent>
    </Popover>
  )
}
