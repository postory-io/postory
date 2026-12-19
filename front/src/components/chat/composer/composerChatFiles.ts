"use client"

import { createContext, useContext } from "react"

import { livePhotos } from "@/components/chat/attachments/ChatPostsContext"
import type { ChatMessage, ChatPhoto } from "@/types/session"

/**
 * What the composer knows of its chat's numbered files: the number the next file
 * gets (`next_attachment_n`), so a new tile shows "Photo 5" before the send, and the files the
 * chat already holds, newest first, for the `@` menu. A composer outside a chat (the start page)
 * has none: its tiles number from 1, its `@` lists only its own.
 */
export interface ComposerChatFiles {
  nextN: number | null
  files: ChatPhoto[]
}

export const ComposerChatFilesContext = createContext<ComposerChatFiles | null>(null)

export const useComposerChatFiles = () => useContext(ComposerChatFilesContext)

/** The chat's numbered files, newest first: every live photo (sent or generated), and the audio the user sent. */
export function chatFilesOf(messages: ChatMessage[]): ChatPhoto[] {
  const audio = messages.flatMap((m) => (m.attachments ?? []).filter((p) => p.audio && p.n && p.url && !p.expired))
  const files = [...livePhotos(messages).filter((p) => !p.element), ...audio]
  const seen = new Set<string>()
  return files
    .filter((p) => (seen.has(p.id) ? false : (seen.add(p.id), true)))
    .sort((a, b) => (b.n ?? 0) - (a.n ?? 0))
}
