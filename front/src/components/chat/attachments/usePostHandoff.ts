"use client"

import { useEffect, useRef } from "react"

import productAnalytics from "@/lib/analytics"
import { onPostHandoff, takePostHandoff } from "@/lib/openPostInChat"
import type { AttachedPostsController } from "./useAttachedPosts"

/**
 * Open in chat's arrival: the post left for this composer (`target`: "home" or the chat's id; null until it can take
 * one) goes into its strip and the ask, if any, to `onAsk` — on load, or at once when the composer is on screen.
 */
export function usePostHandoff(
  target: string | null, posts: AttachedPostsController, onArrive: (ask: string | null) => void,
): void {
  const latest = useRef({ add: posts.add, onArrive })
  useEffect(() => { latest.current = { add: posts.add, onArrive } })
  useEffect(() => {
    if (!target) return
    const take = () => {
      const handoff = takePostHandoff(target)
      if (!handoff) return
      if (handoff.post && latest.current.add(handoff.post)) {
        productAnalytics.capture("chat_post_attached", {
          source: "open_in_chat", surface: target === "home" ? "home" : "chat", post_status: handoff.post.status,
        })
      }
      latest.current.onArrive(handoff.ask)
    }
    take()
    return onPostHandoff(take)
  }, [target])
}

/** The ask put over words already typed, which stay under it. */
export function askOver(ask: string | null, typed: string): string {
  if (!ask) return typed
  return typed.trim() && typed.trim() !== ask.trim() ? `${ask}\n${typed}` : ask
}
