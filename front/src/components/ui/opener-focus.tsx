"use client"

import * as React from "react"

// Radix's modal content (Dialog, AlertDialog, Sheet) returns focus on close only
// to its Trigger; one opened by state (the composer, the media lightbox, the
// "Discard post?" confirm) left focus on BODY, and Radix's own
// scope records focus after a child's autoFocus already moved it inside.
// OpenerCapture mounts with the content and reads document.activeElement during
// render, before any autoFocus commits: the opener. useOpenerFocusReturn's
// onCloseAutoFocus runs the consumer's handler first (its preventDefault wins),
// lets Radix's default (focus the trigger) run, and only where that leaves focus
// on BODY returns it to the opener.
export function OpenerCapture({ targetRef }: { targetRef: React.RefObject<HTMLElement | null> }) {
  const [opener] = React.useState(() => {
    const active = typeof document === "undefined" ? null : document.activeElement
    if (!(active instanceof HTMLElement) || active === document.body) return null
    // A menu's item goes with its menu: the button that opened the menu stays.
    const menuButton = active.closest('[role="menu"]')?.getAttribute("aria-labelledby")
    return (menuButton && document.getElementById(menuButton)) || active
  })
  React.useEffect(() => {
    targetRef.current = opener
  }, [opener, targetRef])
  return null
}

export function useOpenerFocusReturn(onCloseAutoFocus?: (event: Event) => void) {
  const openerRef = React.useRef<HTMLElement | null>(null)
  const handleCloseAutoFocus = (event: Event) => {
    onCloseAutoFocus?.(event)
    if (event.defaultPrevented) return
    const opener = openerRef.current
    openerRef.current = null
    queueMicrotask(() => {
      const active = document.activeElement
      if (active && active !== document.body) return
      if (opener?.isConnected) opener.focus({ preventScroll: true })
    })
  }
  return { openerRef, onCloseAutoFocus: handleCloseAutoFocus }
}
