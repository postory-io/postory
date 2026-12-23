"use client"

import { useCallback, useRef, useState, type ReactNode, type RefObject } from "react"
import { useIntl } from "react-intl"

import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Button } from "@/components/ui/button"

export interface DiscardGuard {
  /** The window's `onOpenChange`: Esc, a click outside, a swipe and the X ask first while `dirty` says so. */
  onOpenChange: (open: boolean) => void
  /** The form sets it to true while closing would lose something, and to false when it goes. */
  dirty: RefObject<boolean>
  /** The question itself: render it beside the window. */
  confirm: ReactNode
}

/**
 * Asks "Discard changes?" before a window whose form holds unsaved work closes. A Save, or a Cancel button that says
 * what it does, calls the window's own `onOpenChange` and is never asked about.
 */
export function useDiscardGuard(onOpenChange: (open: boolean) => void): DiscardGuard {
  const intl = useIntl()
  const dirty = useRef(false)
  const [asking, setAsking] = useState(false)
  const guarded = useCallback((next: boolean) => {
    if (!next && dirty.current) setAsking(true)
    else onOpenChange(next)
  }, [onOpenChange])
  const confirm = (
    <AlertDialog open={asking} onOpenChange={setAsking}>
      <AlertDialogContent data-testid="discard-changes">
        <AlertDialogTitle>{intl.formatMessage({ id: "composer.confirm.discard_changes_title", defaultMessage: "Discard changes?" })}</AlertDialogTitle>
        <AlertDialogDescription>
          {intl.formatMessage({ id: "common.discard_changes_desc", defaultMessage: "Your unsaved changes will be lost." })}
        </AlertDialogDescription>
        <AlertDialogFooter>
          <AlertDialogCancel>{intl.formatMessage({ id: "composer.confirm.keep_editing", defaultMessage: "Keep editing" })}</AlertDialogCancel>
          <Button variant="destructive" data-testid="discard-changes-confirm" onClick={() => {
            setAsking(false)
            onOpenChange(false)
          }}>
            {intl.formatMessage({ id: "composer.confirm.discard_changes", defaultMessage: "Discard changes" })}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
  return { onOpenChange: guarded, dirty, confirm }
}
