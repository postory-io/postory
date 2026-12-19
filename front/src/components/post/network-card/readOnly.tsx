"use client"

import { createContext, useContext, type ReactNode } from "react"

/**
 * A card read by someone who cannot edit the post (the public `/p/` and `/r/`
 * pages, a client): an empty media frame says no "Add a photo or video" to them.
 */
const ReadOnlyContext = createContext(false)

export function CardReadOnly({ children }: { children: ReactNode }) {
  return <ReadOnlyContext.Provider value>{children}</ReadOnlyContext.Provider>
}

export function useCardReadOnly(): boolean {
  return useContext(ReadOnlyContext)
}
