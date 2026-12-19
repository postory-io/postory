"use client"

import { createContext, useContext } from "react"

/**
 * Whether this chat's agent takes connectors: the page that owns the chat
 * (Home's start, a chat page) provides it; a composer with no provider (the Formatter, a media
 * form) has no Connectors tab and no `@` menu. A connected connector is in every chat: the agent
 * reaches for it itself, or the user names it by `@slug` — no per-chat choice is kept.
 */
export interface ComposerToolConnectors {
  /** Home chats, and a card's chat after its first turn (`connectors_available`); else the tab says it cannot. */
  available: boolean
}

export const ComposerToolConnectorsContext = createContext<ComposerToolConnectors | null>(null)

export function useComposerToolConnectors(): ComposerToolConnectors | null {
  return useContext(ComposerToolConnectorsContext)
}
