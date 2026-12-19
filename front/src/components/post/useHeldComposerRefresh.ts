"use client"

import { useEffect, useRef } from "react"

/**
 * Hold a list refresh while a composer drawn inside a list card is open, and
 * run it once when the composer closes.
 *
 * On the posts list the composer lives inside the post card (`PostCardDialogs`,
 * `ScheduleIndicator`). Cancelling an AI app's approved send, or a Remove of
 * the last row, takes the post back to Drafts; refreshing the Scheduled tab at
 * once dropped the card, and the open composer with it, unsaved edits
 * included. A change reported after the composer closed itself (a save closes
 * first, then reports) refreshes at once.
 *
 * `hold` replaces the refresh as the composer's `onScheduledChange` /
 * `onPostCreated`; `onOpenChange` wraps the host's setter.
 */
export function useHeldComposerRefresh(
  isOpen: boolean,
  setOpen: (open: boolean) => void,
  refresh: () => void,
) {
  const composerOpen = useRef(false)
  const refreshOnClose = useRef(false)
  useEffect(() => {
    if (isOpen) composerOpen.current = true
  }, [isOpen])

  const hold = () => {
    if (composerOpen.current) refreshOnClose.current = true
    else refresh()
  }
  const onOpenChange = (open: boolean) => {
    setOpen(open)
    if (open) return
    composerOpen.current = false
    if (refreshOnClose.current) {
      refreshOnClose.current = false
      refresh()
    }
  }
  return { hold, onOpenChange }
}
