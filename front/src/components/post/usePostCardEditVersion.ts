"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import type { Post } from "@/types/post"

/**
 * The copy a posts-list card last read or wrote.
 *
 * Its text saves send `editVersionRef` back (`expectEditVersion`), so a card
 * left open on an older copy is refused (409 `post_changed`) instead of
 * overwriting a newer one saved in another tab. Every save's answer goes
 * through `trackSaved`; a fresh read of the list (a new `post.editVersion`)
 * takes over again. `latestPost` is the post the card's composer opens on:
 * the last save's answer until the list reads it again, so the composer never
 * opens on the text the card just replaced.
 */
export function usePostCardEditVersion(post: Post) {
  const editVersionRef = useRef(post.editVersion)
  useEffect(() => {
    editVersionRef.current = post.editVersion
  }, [post.editVersion])
  // A save's answer, with the list's read it was made over: a new read wins.
  const [saved, setSaved] = useState<{ post: Post; over: string | undefined } | null>(null)
  const trackSaved = useCallback((next: Post) => {
    editVersionRef.current = next.editVersion
    setSaved({ post: next, over: post.editVersion })
  }, [post.editVersion])
  const latestPost = saved && saved.post.id === post.id && saved.over === post.editVersion ? saved.post : post
  return { editVersionRef, trackSaved, latestPost }
}
