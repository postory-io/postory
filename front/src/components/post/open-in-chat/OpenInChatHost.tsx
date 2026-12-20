"use client"

import { useEffect, useRef, useState } from "react"
import { useRouter } from "next/navigation"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { SESSION_BASE, START_PATH } from "@/components/studio/agentRoutes"
import productAnalytics from "@/lib/analytics"
import { handOffPost, onOpenPostInChat, type OpenInChatRequest } from "@/lib/openPostInChat"
import { reportClientError } from "@/lib/reportClientError"
import { getAttachedPost, listPostChats } from "@/services/attachedPosts"
import type { AttachedPost, PostChat } from "@/types/attachedPost"
import { OpenInChatDialog } from "./OpenInChatDialog"

interface Choice {
  request: OpenInChatRequest
  post: AttachedPost | null
  chats: PostChat[]
}

/**
 * Open in chat for the whole signed-in app (`openPostInChat`): reads the post and the chats that hold it, then Home
 * with the post in its composer when none does, else the choice of a chat (`OpenInChatDialog`). Pressed in a chat's
 * own post window, it goes to that chat.
 */
export function OpenInChatHost() {
  const { formatMessage } = useIntl()
  const router = useRouter()
  const [choice, setChoice] = useState<Choice | null>(null)
  /** The press being answered: a later one takes its place. */
  const pressRef = useRef(0)

  const go = (opened: Choice, chatId: string | null) => {
    setChoice(null)
    productAnalytics.capture("post_open_in_chat_chosen", {
      source: opened.request.source,
      choice: opened.request.sessionId ? "same_chat" : chatId ? "existing_chat" : "new_chat",
      chat_count: opened.chats.length,
    })
    handOffPost(chatId ?? "home", { post: opened.post, ask: opened.request.ask?.trim() || null })
    const href = chatId ? `${SESSION_BASE}/${chatId}` : START_PATH
    if (window.location.pathname !== href) router.push(href)
  }

  const open = async (request: OpenInChatRequest) => {
    const press = ++pressRef.current
    productAnalytics.capture("post_open_in_chat_clicked", { source: request.source, has_ask: !!request.ask?.trim() })
    try {
      const [post, chats] = await Promise.all([
        request.postId ? getAttachedPost(request.postId) : null,
        request.postId && !request.sessionId ? listPostChats(request.postId) : [],
      ])
      if (press !== pressRef.current) return
      if (post && !post.attachable) {
        toast(formatMessage({ id: "posts.open_in_chat.not_open", defaultMessage: "This post can't be opened in a chat any more: it was published or archived." }))
        return
      }
      const opened = { request, post, chats }
      if (request.sessionId || chats.length === 0) go(opened, request.sessionId ?? null)
      else setChoice(opened)
    } catch (error) {
      if (press !== pressRef.current) return
      reportClientError("[openInChat] Failed to open a post in a chat", error)
      toast.error(formatMessage({ id: "posts.open_in_chat.failed", defaultMessage: "Couldn't open this post in a chat. Try again." }))
    }
  }
  const openRef = useRef(open)
  useEffect(() => { openRef.current = open })
  useEffect(() => onOpenPostInChat((request) => { void openRef.current(request) }), [])

  return (
    <OpenInChatDialog
      chats={choice?.chats ?? null}
      onOpenChange={(next) => { if (!next) setChoice(null) }}
      onChoose={(chatId) => { if (choice) go(choice, chatId) }}
    />
  )
}
