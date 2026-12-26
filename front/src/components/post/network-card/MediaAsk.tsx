"use client"

import { createContext, useContext, type ReactNode } from "react"
import { ImageIcon } from "lucide-react"
import { useIntl } from "react-intl"
import { cn } from "@/lib/utils"
import { useCardReadOnly } from "./readOnly"

const MediaAskActionContext = createContext<(() => void) | null>(null)

/** The card's host can add media (the composer's preview): the empty frame's ask is a button that runs `onAdd`. No host, or null: plain words. */
export function MediaAskAction({ onAdd, children }: { onAdd: (() => void) | null; children: ReactNode }) {
  return <MediaAskActionContext.Provider value={onAdd}>{children}</MediaAskActionContext.Provider>
}

/** What a press on the empty frame's ask does; null: the ask is no control here. */
export function useMediaAskAction(): (() => void) | null {
  return useContext(MediaAskActionContext)
}

/** The ask as a button, in its own look: it only answers the pointer and the keyboard. */
export const MEDIA_ASK_BUTTON = "cursor-pointer transition-opacity hover:opacity-80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"

/**
 * The one empty-media ask of a network that needs a photo or video (Pinterest,
 * Instagram…): a compact block, never a full-size empty frame (
 * the same small placeholder on every network where media is required). A button
 * where its host adds media (`MediaAskAction`), else plain.
 */
export function MediaAsk({ className, label }: { className?: string; /** The words under the icon (none read-only, `CardReadOnly`). */ label?: boolean }) {
  const intl = useIntl()
  const readOnly = useCardReadOnly()
  const onAdd = useMediaAskAction()
  if (label === undefined) label = !readOnly
  const look = cn("flex h-32 w-full flex-col items-center justify-center gap-1.5 rounded-lg bg-panel text-faint", className)
  const words = (
    <>
      <ImageIcon className="size-6" aria-hidden />
      {label && <span className="text-xs">{intl.formatMessage({ id: "composer.preview.add_media", defaultMessage: "Add a photo or video" })}</span>}
    </>
  )
  // Without its words a button would have no name.
  return onAdd && label ? (
    <button type="button" data-testid="network-card-media-ask" onClick={onAdd} className={cn(look, MEDIA_ASK_BUTTON)}>{words}</button>
  ) : (
    <div data-testid="network-card-media-ask" className={look}>{words}</div>
  )
}
