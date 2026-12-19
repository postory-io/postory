"use client"

import * as React from "react"

import type { PostMedia } from "@/types/post"

/**
 * A chat's post cards' image buttons: Generate image (`media`
 * absent) puts "Create an image for post N" in the composer; Edit with AI on one of
 * its images puts that image there to say the change ("What should change?"); the
 * focus goes there. Provided by the chat page for its owner; absent (a read-only
 * view), the cards offer neither.
 */
export interface ChatImageActionsValue {
  forPost: (postId: string, media?: PostMedia) => void
}

const ChatImageActionsContext = React.createContext<ChatImageActionsValue | null>(null)

export const ChatImageActionsProvider = ChatImageActionsContext.Provider

export function useChatImageActions(): ChatImageActionsValue | null {
  return React.useContext(ChatImageActionsContext)
}
