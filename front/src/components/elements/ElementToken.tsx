"use client"

import { useRef, useState } from "react"
import dynamic from "next/dynamic"
import { useIntl } from "react-intl"

import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { cn } from "@/lib/utils"
import type { Element } from "@/types/elements"

import { ElementPreviewBody } from "./ElementPreviewBody"

// Lazy: its form's own text field draws this preview, an import cycle.
const ElementEditor = dynamic(() => import("./ElementEditor").then((m) => m.ElementEditor), { ssr: false })

/**
 * An `@element` in a sent message: the accent colour, and its preview — cover, category
 * and text — on hover or a click (a tap on touch). Colour only, so the line keeps its rhythm.
 */
export function ElementToken({ item, text, className }: { item: Element; text: string; className?: string }) {
  const intl = useIntl()
  const [open, setOpen] = useState(false)
  const [editing, setEditing] = useState(false)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const hold = () => { if (timer.current) clearTimeout(timer.current) }
  const closeSoon = () => {
    hold()
    timer.current = setTimeout(() => setOpen(false), 180)
  }
  return (
    <>
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          type="button"
          data-testid="element-token"
          aria-label={intl.formatMessage({ id: "elements.preview_named", defaultMessage: "Preview {name}" }, { name: item.name })}
          onPointerEnter={(event) => { if (event.pointerType === "mouse") { hold(); setOpen(true) } }}
          onPointerLeave={(event) => { if (event.pointerType === "mouse") closeSoon() }}
          className={cn("inline cursor-pointer rounded-sm p-0 align-baseline font-[inherit] outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring", className)}
        >
          {text}
        </button>
      </PopoverTrigger>
      <PopoverContent
        side="top"
        align="start"
        sideOffset={6}
        aria-label={item.name}
        onOpenAutoFocus={(event) => event.preventDefault()}
        onPointerEnter={hold}
        onPointerLeave={closeSoon}
        className="w-80 max-w-[calc(100vw-2rem)] space-y-3 p-4 text-left"
        data-testid="element-token-preview"
      >
        <ElementPreviewBody item={item} onEdit={() => { hold(); setOpen(false); setEditing(true) }} />
      </PopoverContent>
    </Popover>
    {editing && <ElementEditor item={item} onClose={() => setEditing(false)} />}
    </>
  )
}
