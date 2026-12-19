"use client"

import * as React from "react"
import { Images, Plus, Smartphone } from "lucide-react"
import { useIntl } from "react-intl"
import { MediaLibraryDialog } from "@/components/media/MediaLibraryDialog"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { GLASS_MENU_ICON, GLASS_MENU_ITEM, GLASS_POPOVER } from "@/components/chat/composer/glass"
import { CHAT_ACCEPT } from "@/lib/mediaTypes"
import type { MediaAsset } from "@/services/mediaLibrary"
import { Hint } from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"

/** The picker lists photos, videos, MP3/WAV audio (a video's audio) and PDF, DOCX, TXT or Markdown documents;
 * on a phone it offers the camera or the gallery (iOS hands HEIC over as JPEG). */
const ACCEPT = CHAT_ACCEPT

interface AttachButtonProps {
  onFiles: (files: File[]) => void
  /** Library images picked for this message; absent, the tile offers the device alone. */
  onLibraryPick?: (assets: MediaAsset[]) => void
  /** Places left in this message: the library picker's limit. */
  libraryRoom?: number
  /** Each new value opens the menu, as a click on the tile would (the start page's "Caption my photo"). */
  openSignal?: number
  disabled?: boolean
  /** The tile's size, its host's (the attached tiles beside it are the same). */
  className?: string
  /** Its hint in place of "Attach files" (a video model picked: what files do for it). */
  hint?: string
}

/**
 * The composer's attach tile, a "+" at the text's top left: a menu of "From device" (the system picker) and
 * "From library" (the media library, pick-only: images, up to the places left
 * in this message; each is copied into the chat).
 */
export function AttachButton({ onFiles, onLibraryPick, libraryRoom = 0, openSignal = 0, disabled = false, className, hint }: AttachButtonProps) {
  const intl = useIntl()
  const inputRef = React.useRef<HTMLInputElement>(null)
  const [libraryOpen, setLibraryOpen] = React.useState(false)
  const [menuOpen, setMenuOpen] = React.useState(false)
  // Opened from outside, the menu drops below the tile so the seeded prompt beside it stays readable.
  const [fromSignal, setFromSignal] = React.useState(false)
  // A request from outside the composer opens the menu (handled while rendering, as a prop change).
  const [seenSignal, setSeenSignal] = React.useState(openSignal)
  if (openSignal !== seenSignal) {
    setSeenSignal(openSignal)
    if (!disabled && onLibraryPick) {
      setMenuOpen(true)
      setFromSignal(true)
    }
  }
  const onMenuOpenChange = (open: boolean) => {
    setMenuOpen(open)
    setFromSignal(false)
  }
  const label = intl.formatMessage({ id: "chat.attach.button", defaultMessage: "Attach photos, videos, audio or documents" })
  const tip = hint ?? label
  // Each menu row is named by its label; its hint describes it.
  const deviceHintId = React.useId()
  const libraryHintId = React.useId()

  const trigger = (
    <button
      type="button"
      data-testid="chat-attach"
      aria-label={label}
      disabled={disabled}
      onClick={onLibraryPick ? undefined : () => inputRef.current?.click()}
      className={cn(
        "inline-flex size-16 shrink-0 cursor-pointer items-center justify-center rounded-xl bg-glass-chip text-dim outline-none transition-colors",
        "hover:bg-glass-chip-hover hover:text-ink data-[state=open]:bg-glass-chip-hover data-[state=open]:text-ink",
        "focus-visible:ring-2 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-50",
        className,
      )}
    >
      <Plus className="size-5" strokeWidth={1.75} aria-hidden />
    </button>
  )

  return (
    <>
      {onLibraryPick ? (
        <DropdownMenu modal={false} open={menuOpen} onOpenChange={onMenuOpenChange}>
          {/* On a span: as the trigger's own, the hint's data-state would hide the menu's open look. */}
          <Hint content={tip} tapToOpen={false}>
            <span className="inline-flex">
              <DropdownMenuTrigger asChild>{trigger}</DropdownMenuTrigger>
            </span>
          </Hint>
          {/* Opened from outside, the seeded prompt takes focus: the menu stays until a choice, Escape or a click away,
              below the tile (flipped up only when there is no room) so it never covers that prompt. */}
          <DropdownMenuContent align="start" side={fromSignal ? "bottom" : "top"} className={`${GLASS_POPOVER} w-72 p-1.5`} data-testid="chat-attach-menu" onFocusOutside={(e) => e.preventDefault()}>
            <DropdownMenuItem data-testid="chat-attach-device" className={GLASS_MENU_ITEM} aria-describedby={deviceHintId} onSelect={() => inputRef.current?.click()}>
              <span className={GLASS_MENU_ICON} aria-hidden><Smartphone /></span>
              <MenuLabel
                label={intl.formatMessage({ id: "chat.attach.from_device", defaultMessage: "From device" })}
                hint={intl.formatMessage({ id: "chat.attach.from_device_hint", defaultMessage: "Photos, videos, audio or documents (PDF, DOCX, TXT, MD)" })}
                hintId={deviceHintId}
              />
            </DropdownMenuItem>
            <DropdownMenuItem
              data-testid="chat-attach-library"
              className={GLASS_MENU_ITEM}
              aria-describedby={libraryHintId}
              disabled={libraryRoom <= 0}
              onSelect={() => setLibraryOpen(true)}
            >
              <span className={GLASS_MENU_ICON} aria-hidden><Images /></span>
              <MenuLabel
                label={intl.formatMessage({ id: "chat.attach.from_library", defaultMessage: "From library" })}
                hint={intl.formatMessage({ id: "chat.attach.from_library_hint", defaultMessage: "Files in your media library" })}
                hintId={libraryHintId}
              />
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      ) : <Hint content={tip}>{trigger}</Hint>}
      <input
        ref={inputRef}
        type="file"
        multiple
        accept={ACCEPT}
        className="hidden"
        data-testid="chat-attach-input"
        tabIndex={-1}
        aria-hidden
        onChange={(e) => {
          const files = Array.from(e.target.files ?? [])
          // The same file picked again must fire change again.
          e.target.value = ""
          if (files.length) onFiles(files)
        }}
      />
      {onLibraryPick && libraryOpen && (
        <MediaLibraryDialog
          open
          onOpenChange={setLibraryOpen}
          maxSelect={Math.max(1, libraryRoom)}
          allowVideoPick
          onPicked={onLibraryPick}
        />
      )}
    </>
  )
}

/** A glass menu row's words: the label and a one-line muted hint under it. */
function MenuLabel({ label, hint, hintId }: { label: string; hint: string; hintId: string }) {
  return (
    <span className="flex min-w-0 flex-col">
      <span className="truncate">{label}</span>
      <span id={hintId} aria-hidden className="truncate text-xs text-faint">{hint}</span>
    </span>
  )
}
