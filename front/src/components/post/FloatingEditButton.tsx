"use client"

import { useRef, useMemo, type RefObject } from "react"
import { createPortal } from "react-dom"
import { Pencil } from "lucide-react"
import { useIntl } from "react-intl"
import { Button } from "@/components/ui/button"

interface FloatingEditButtonProps {
  rect: { top: number; left: number; width: number }
  onClick: () => void
  /** Ref to an element inside the button's logical parent tree.
   *  Used to detect if we're inside a dialog/sheet and portal there
   *  instead of document.body (avoids Radix Dialog inert issue). */
  anchorRef?: RefObject<HTMLElement | null>
}

export function FloatingEditButton({ rect, onClick, anchorRef }: FloatingEditButtonProps) {
  const { formatMessage } = useIntl()
  // rect.top is already the final button position (pre-computed in the hook)
  const top = rect.top
  const left = rect.left
  // Guard against double-firing (pointerdown + touchend both calling onClick)
  const firedRef = useRef(false)

  // When inside a Radix Dialog (e.g. mobile Sheet), portal to the dialog element
  // instead of document.body. Radix marks siblings of its portal as inert,
  // which would make a document.body-portaled button unclickable.
  const portalContainer = useMemo(() => {
    const el = anchorRef?.current
    if (el) {
      const dialog = el.closest('[role="dialog"]')
      if (dialog) return dialog as HTMLElement
    }
    return document.body
  }, [anchorRef])

  const handleAction = () => {
    if (firedRef.current) return
    firedRef.current = true
    onClick()
    // Reset after a tick so the button can be reused if the component stays mounted
    requestAnimationFrame(() => { firedRef.current = false })
  }

  return createPortal(
    <div
      data-floating-edit-button
      className="fixed z-50 animate-in fade-in-0 zoom-in-95"
      style={{
        top: `${top}px`,
        left: `${left}px`,
        transform: "translateX(-50%)",
      }}
    >
      <Button
        variant="interactive"
        size="xs"
        onPointerDown={(e) => {
          // Prevent the textarea from losing focus (and losing the selection)
          e.preventDefault()
          handleAction()
        }}
        onTouchEnd={(e) => {
          // Fallback for mobile browsers where pointerdown + preventDefault
          // doesn't reliably fire or prevent default behavior
          e.preventDefault()
          handleAction()
        }}
      >
        <Pencil className="size-3" />
        {formatMessage({ id: "composer.floating_edit.edit_in_chat", defaultMessage: "Edit in chat" })}
      </Button>
    </div>,
    portalContainer
  )
}
