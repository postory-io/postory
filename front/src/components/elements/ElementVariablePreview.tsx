"use client"

import * as React from "react"
import dynamic from "next/dynamic"

import { Popover, PopoverAnchor, PopoverContent } from "@/components/ui/popover"

import type { Element } from "@/types/elements"

import { ElementPreviewBody } from "./ElementPreviewBody"

// Lazy: its form's own text field draws this preview, an import cycle.
const ElementEditor = dynamic(() => import("./ElementEditor").then((m) => m.ElementEditor), { ssr: false })

interface ElementVariablePreviewProps {
  items?: readonly Element[]
  value: string
  mirrorRef: React.RefObject<HTMLDivElement | null>
  textareaRef: React.RefObject<HTMLTextAreaElement | null>
  children: React.ReactNode
}

/** Hit-test the mirror, leaving the native textarea in charge of selection and editing. */
export function ElementVariablePreview({ items, value, mirrorRef, textareaRef, children }: ElementVariablePreviewProps) {
  const [target, setTarget] = React.useState<{ element: HTMLElement; slug: string; value: string } | null>(null)
  // TextMenu owns this combobox state, including Escape dismissal and caret moves.
  // Subscribe to the actual menu rather than deriving another query from the text.
  const autocompleteOpen = React.useSyncExternalStore(
    React.useCallback((notify) => {
      const field = textareaRef.current
      if (!field) return () => {}
      const observer = new MutationObserver(() => {
        if (field.getAttribute("aria-expanded") === "true") setTarget(null)
        notify()
      })
      observer.observe(field, { attributes: true, attributeFilter: ["aria-expanded"] })
      return () => observer.disconnect()
    }, [textareaRef]),
    React.useCallback(() => textareaRef.current?.getAttribute("aria-expanded") === "true", [textareaRef]),
    () => false,
  )
  const anchor = React.useMemo(() => target ? { current: target.element } : undefined, [target])
  const timer = React.useRef<ReturnType<typeof setTimeout> | null>(null)
  const focusScroll = React.useRef<number | null>(null)
  const contentRef = React.useRef<HTMLDivElement>(null)
  // The element its Edit opened, in its own form over the composer.
  const [editing, setEditing] = React.useState<Element | null>(null)
  const cancelClose = () => {
    if (timer.current) clearTimeout(timer.current)
  }
  const closeSoon = () => {
    cancelClose()
    timer.current = setTimeout(() => setTarget(null), 180)
  }
  React.useEffect(() => () => { if (timer.current) clearTimeout(timer.current) }, [])
  const item = !autocompleteOpen && target?.value === value ? items?.find((one) => one.slug === target.slug) : undefined
  const openFor = (element: HTMLElement) => {
    const slug = element.dataset.elementPreview
    if (!slug || !element.isConnected || textareaRef.current?.getAttribute("aria-expanded") === "true") return
    cancelClose()
    setTarget((previous) => previous?.element === element && previous.value === value ? previous : { element, slug, value })
  }

  return (
    <Popover open={!!item} onOpenChange={(open) => { if (!open) setTarget(null) }}>
      <div
        className="relative"
        onPointerMove={(event) => {
          if (!items?.length) return
          if (contentRef.current?.contains(event.target as Node)) return
          const hit = Array.from(mirrorRef.current?.querySelectorAll<HTMLElement>("[data-element-preview]") ?? []).find((element) =>
            Array.from(element.getClientRects()).some((rect) => event.clientX >= rect.left && event.clientX <= rect.right
              && event.clientY >= rect.top && event.clientY <= rect.bottom),
          )
          if (hit) openFor(hit)
          else closeSoon()
        }}
        onPointerLeave={closeSoon}
        onFocusCapture={(event) => {
          if (event.target instanceof HTMLElement && event.target.dataset.elementPreview) openFor(event.target)
        }}
        onBlurCapture={(event) => {
          if (event.relatedTarget instanceof Node && (contentRef.current?.contains(event.relatedTarget)
            || mirrorRef.current?.contains(event.relatedTarget))) return
          closeSoon()
        }}
        onKeyDownCapture={(event) => {
          if (event.key === "Escape" && item) {
            event.preventDefault()
            event.stopPropagation()
            setTarget(null)
          }
          if (event.target instanceof HTMLElement && event.target.dataset.elementPreview
            && (event.key === "Enter" || event.key === " ")) {
            event.preventDefault()
            openFor(event.target)
          }
        }}
        onScrollCapture={(event) => {
          const mirror = mirrorRef.current
          const field = textareaRef.current
          if (event.target === mirror) {
            // Tabbing to an offscreen token scrolls its mirror. Move native editing
            // with it; a mirror scroll copied from the textarea already matches.
            const focused = document.activeElement
            if (mirror && field && mirror.scrollTop !== field.scrollTop
              && focused instanceof HTMLElement && mirror.contains(focused)) {
              field.scrollTop = mirror.scrollTop
              mirror.scrollTop = field.scrollTop
              focusScroll.current = field.scrollTop
              openFor(focused)
            }
            return
          }
          if (event.target === field && field && focusScroll.current === field.scrollTop) {
            focusScroll.current = null
            return
          }
          focusScroll.current = null
          setTarget(null)
        }}
      >
        {children}
        {anchor && <PopoverAnchor virtualRef={anchor} />}
      </div>
      {item && (
        <PopoverContent
          ref={contentRef}
          side="top"
          align="start"
          sideOffset={8}
          aria-label={item.name}
          onOpenAutoFocus={(event) => event.preventDefault()}
          onFocusOutside={(event) => {
            if (event.target instanceof HTMLElement && event.target.dataset.elementPreview
              && mirrorRef.current?.contains(event.target)) event.preventDefault()
          }}
          onCloseAutoFocus={(event) => {
            event.preventDefault()
            if (document.activeElement === document.body) textareaRef.current?.focus({ preventScroll: true })
          }}
          onPointerEnter={cancelClose}
          onPointerLeave={closeSoon}
          onFocusCapture={cancelClose}
          onBlurCapture={(event) => {
            if (!event.currentTarget.contains(event.relatedTarget as Node | null)) closeSoon()
          }}
          className="w-80 max-w-[calc(100vw-2rem)] space-y-3 p-4"
        >
          <ElementPreviewBody item={item} onEdit={() => { cancelClose(); setTarget(null); setEditing(item) }} />
        </PopoverContent>
      )}
      {editing && <ElementEditor item={editing} onClose={() => setEditing(null)} />}
    </Popover>
  )
}
