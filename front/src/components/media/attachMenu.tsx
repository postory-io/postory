"use client"

import type { ReactNode } from "react"
import { Images, Plus, Smartphone } from "lucide-react"
import { useIntl } from "react-intl"

import { GLASS_MENU_ICON, GLASS_MENU_ITEM, GLASS_POPOVER } from "@/components/chat/composer/glass"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { cn } from "@/lib/utils"

/*
 * The AI windows' "+" and attached-photo tiles, a leaf of their own: Change video uses them, and
 * reaching them through promptBar (which pulls in the skills and elements panels) made an eager
 * import cycle back to MediaLibraryDialog.
 */

/** An attached photo or video: the "+" tile's square (64 px, its radius), the file cropped to fill it. */
export const THUMB = "group/thumb relative block size-16 shrink-0 overflow-hidden rounded-xl bg-line2"
/** An attached photo's × in its corner: on hover and focus, always on touch. */
export const THUMB_REMOVE = "absolute right-1 top-1 flex size-5 pointer-coarse:size-6 pointer-coarse:after:absolute pointer-coarse:after:-inset-2.5 cursor-pointer items-center justify-center rounded-full bg-black/60 text-white opacity-0 transition-opacity group-hover/thumb:opacity-100 focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring [@media(hover:none)]:opacity-100"
const ATTACH_TILE = "inline-flex size-16 cursor-pointer items-center justify-center rounded-xl bg-glass-chip text-dim outline-none transition-colors hover:bg-glass-chip-hover hover:text-ink focus-visible:ring-2 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-50 data-[state=open]:bg-glass-chip-hover"

/** A menu row of the "+" (its icon in a small tile). */
export interface AttachSource {
  key: string
  label: string
  icon: ReactNode
  onSelect: () => void
  testId?: string
}

/**
 * The bar's "+": a photo from the device or the library (and, where the window has one, this
 * chat). `wrap` puts a reason around a dead trigger (a full row's tooltip).
 */
export function AttachMenu({ id, label, disabled, onDevice, onLibrary, extra = [], testIds, wrap, icon, className, hint }: {
  id?: string
  /** Its accessible name ("Add start photo"). */
  label: string
  /** The trigger's icon and look when not the "+" (a reference photos tile). */
  icon?: ReactNode
  className?: string
  /** One line over the sources: what the photo is for. */
  hint?: string
  disabled?: boolean
  onDevice: () => void
  onLibrary: () => void
  extra?: AttachSource[]
  testIds: { trigger: string; device: string; library: string; menu?: string }
  wrap?: (trigger: ReactNode) => ReactNode
}) {
  const intl = useIntl()
  const sources: AttachSource[] = [
    { key: "device", label: intl.formatMessage({ id: "chat.attach.from_device", defaultMessage: "From device" }), icon: <Smartphone />, onSelect: onDevice, testId: testIds.device },
    { key: "library", label: intl.formatMessage({ id: "chat.attach.from_library", defaultMessage: "From library" }), icon: <Images />, onSelect: onLibrary, testId: testIds.library },
    ...extra,
  ]
  const trigger = (
    <DropdownMenuTrigger asChild>
      <button id={id} type="button" disabled={disabled} data-testid={testIds.trigger} aria-label={label} className={className ?? ATTACH_TILE}>
        {icon ?? <Plus className="size-5" strokeWidth={1.75} aria-hidden />}
      </button>
    </DropdownMenuTrigger>
  )
  return (
    <DropdownMenu modal={false}>
      {wrap ? wrap(trigger) : trigger}
      <DropdownMenuContent align="start" side="top" className={cn(GLASS_POPOVER, "w-64 p-1.5")} data-testid={testIds.menu}>
        {hint && <p className="px-2 pb-1.5 pt-1 text-xs text-dim">{hint}</p>}
        {sources.map((source) => (
          <DropdownMenuItem key={source.key} data-testid={source.testId} className={GLASS_MENU_ITEM} onSelect={source.onSelect}>
            <span className={GLASS_MENU_ICON} aria-hidden>{source.icon}</span>
            {source.label}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
