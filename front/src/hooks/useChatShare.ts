"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import analytics from "@/lib/analytics"
import { reportClientError } from "@/lib/reportClientError"
import {
  createChatShareLink,
  getChatShareLink,
  revokeChatShareLink,
  type ChatShareLink,
} from "@/services/chatShareLinks"

/** A chat became public or private on this page: its header, its row in the chat list and the open dialog follow. */
export const CHAT_SHARE_CHANGED_EVENT = "postory:chat-share-changed"

export interface ChatShareChange {
  sessionId: string
  link: ChatShareLink | null
}

function announce(change: ChatShareChange): void {
  window.dispatchEvent(new CustomEvent<ChatShareChange>(CHAT_SHARE_CHANGED_EVENT, { detail: change }))
}

/** Calls `onChange` for every chat made public or private on this page. */
export function useChatShareChanges(onChange: (change: ChatShareChange) => void): void {
  const latest = useRef(onChange)
  useEffect(() => { latest.current = onChange })
  useEffect(() => {
    const listen = (event: Event) => latest.current((event as CustomEvent<ChatShareChange>).detail)
    window.addEventListener(CHAT_SHARE_CHANGED_EVENT, listen)
    return () => window.removeEventListener(CHAT_SHARE_CHANGED_EVENT, listen)
  }, [])
}

/**
 * One chat's public link. `link`: undefined until it is read, null while the chat is private. It is
 * read each time `enabled` turns on (a dialog opens, a turn ends: the agent can share the chat in one)
 * and, while `watch` is on, when the owner comes back to this window: another tab may have made the chat
 * public. A read that fails never leaves "private" standing.
 */
export function useChatShare(sessionId: string, { enabled, watch = enabled, surface }: { enabled: boolean; watch?: boolean; surface: "chat" | "list" }) {
  const [link, setLink] = useState<ChatShareLink | null | undefined>(undefined)
  const [failed, setFailed] = useState(false)
  const [busy, setBusy] = useState(false)
  // A read that started before a change must not put the old state back.
  const version = useRef(0)

  const read = useCallback(async () => {
    const asked = ++version.current
    setFailed(false)
    try {
      const found = await getChatShareLink(sessionId)
      if (asked === version.current) setLink(found)
    } catch (error) {
      if (asked !== version.current) return
      setFailed(true)
      setLink((known) => known ?? undefined)
      reportClientError("Read chat share link", error)
    }
  }, [sessionId])

  useEffect(() => {
    if (enabled) void read()
  }, [enabled, read])

  useEffect(() => {
    if (!watch) return
    const again = () => { void read() }
    window.addEventListener("focus", again)
    return () => window.removeEventListener("focus", again)
  }, [watch, read])

  useChatShareChanges((change) => {
    if (change.sessionId !== sessionId) return
    version.current += 1
    setLink(change.link)
  })

  /** Public (true) or private (false); throws the request's error for the caller to show. */
  const setPublic = useCallback(async (next: boolean) => {
    setBusy(true)
    try {
      let made: ChatShareLink | null = null
      if (next) made = await createChatShareLink(sessionId)
      else await revokeChatShareLink(sessionId)
      announce({ sessionId, link: made })
      analytics.capture(next ? "chat_made_public" : "chat_made_private", { surface })
      return made
    } finally {
      setBusy(false)
    }
  }, [sessionId, surface])

  return { link, isPublic: !!link, failed, busy, setPublic, retry: read }
}
