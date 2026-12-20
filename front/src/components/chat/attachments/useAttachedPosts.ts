"use client"

import { useCallback, useMemo, useRef, useState } from "react"
import { useIntl } from "react-intl"
import type { AttachedPost, PostPreview } from "@/types/attachedPost"

/** The most posts one message brings (the server's `draft_ids` cap). */
export const MAX_ATTACHED_POSTS = 5

/**
 * The saved posts a message brings (`draft_ids`), beside its photos and files and apart from them: a post takes no
 * photo number, no place in the photos' limit, and its × only takes it off this message.
 */
export interface AttachedPostsController {
  /** This composer takes posts (the chat's and Home's; not the image and video windows). */
  enabled: boolean
  items: PostPreview[]
  /** "At most 5 posts", cleared by the next change. */
  notice: string | null
  /** False when it did not go in: no room, or no draft or scheduled post. */
  add: (post: AttachedPost) => boolean
  remove: (id: string) => void
  /** The posts for a send; the composer keeps none. */
  takeForSend: () => PostPreview[]
  /** A failed send's posts, back before any added since. */
  restore: (posts: PostPreview[]) => void
}

export const NO_ATTACHED_POSTS: AttachedPostsController = {
  enabled: false,
  items: [],
  notice: null,
  add: () => false,
  remove: () => {},
  takeForSend: () => [],
  restore: () => {},
}

export function useAttachedPosts(enabled: boolean): AttachedPostsController {
  const { formatMessage } = useIntl()
  const [items, setItems] = useState<PostPreview[]>([])
  const [notice, setNotice] = useState<string | null>(null)
  // What the callbacks read and write, never behind the state.
  const itemsRef = useRef<PostPreview[]>([])
  const commit = useCallback((next: PostPreview[]) => {
    itemsRef.current = next
    setItems(next)
    setNotice(null)
  }, [])

  const add = useCallback((post: AttachedPost) => {
    if (!enabled || !post.attachable) return false
    if (itemsRef.current.some((item) => item.id === post.id)) return true
    if (itemsRef.current.length >= MAX_ATTACHED_POSTS) {
      setNotice(formatMessage({ id: "chat.attach.too_many_posts", defaultMessage: "At most {max} posts per message." }, { max: MAX_ATTACHED_POSTS }))
      return false
    }
    commit([...itemsRef.current, post])
    return true
  }, [enabled, commit, formatMessage])

  const remove = useCallback((id: string) => commit(itemsRef.current.filter((item) => item.id !== id)), [commit])

  const takeForSend = useCallback(() => {
    const taken = itemsRef.current
    if (taken.length) commit([])
    return taken
  }, [commit])

  const restore = useCallback((posts: PostPreview[]) => {
    if (!enabled || posts.length === 0) return
    const back = new Set(posts.map((post) => post.id))
    commit([...posts, ...itemsRef.current.filter((item) => !back.has(item.id))].slice(0, MAX_ATTACHED_POSTS))
  }, [enabled, commit])

  return useMemo(
    () => (enabled ? { enabled, items, notice, add, remove, takeForSend, restore } : NO_ATTACHED_POSTS),
    [enabled, items, notice, add, remove, takeForSend, restore],
  )
}
