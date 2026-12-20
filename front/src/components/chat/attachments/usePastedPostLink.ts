"use client"

import { useCallback, useEffect, useRef } from "react"

import productAnalytics from "@/lib/analytics"
import { pastedPostLink } from "@/lib/postLink"
import { reportClientError } from "@/lib/reportClientError"
import { ApiError } from "@/services/apiError"
import { resolvePostLink } from "@/services/attachedPosts"
import type { AttachedPostsController } from "./useAttachedPosts"

/**
 * A pasted link to the user's own draft or scheduled post becomes the post's tile. The link goes into the text as any
 * paste and leaves it once the server knows the post; no post, one already out, or no room: it stays a link, which
 * the server reads from the message too. Sent or edited away meanwhile, nothing is added.
 */
export function usePastedPostLink(
  posts: AttachedPostsController, message: string, setMessage: (message: string) => void, surface: "home" | "chat",
): (text: string) => void {
  const latest = useRef({ posts, message, setMessage })
  useEffect(() => { latest.current = { posts, message, setMessage } })
  return useCallback((text: string) => {
    const link = latest.current.posts.enabled ? pastedPostLink(text) : null
    if (!link) return
    resolvePostLink(link).then((post) => {
      const now = latest.current
      if (!now.message.includes(link) || !now.posts.add(post)) return
      productAnalytics.capture("chat_post_attached", { source: "link", surface, post_status: post.status })
      now.setMessage(now.message.replace(link, "").replace(/[ \t]{2,}/g, " ").trimStart())
    }).catch((error: unknown) => {
      // No post of theirs: an ordinary link.
      if (error instanceof ApiError && error.status === 404) return
      reportClientError("[usePastedPostLink] Failed to resolve a pasted link", error)
    })
  }, [surface])
}
