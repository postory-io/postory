"use client"

import * as React from "react"

import type { VideoCardActions } from "./videoCardParts"

/**
 * A chat's video actions for a viewer that no card opens — a video the user attached (Recreate in 1080p on it,
 * "every video below 1080p in chat"). Provided by the chat page for its owner; absent (a read-only
 * view), the viewer offers none.
 */
const ChatVideoActionsContext = React.createContext<VideoCardActions | null>(null)

export const ChatVideoActionsProvider = ChatVideoActionsContext.Provider

export function useChatVideoActions(): VideoCardActions | null {
  return React.useContext(ChatVideoActionsContext)
}
