"use client"

import { useEffect, useRef, useState, type MouseEvent, type ReactNode } from "react"
import { ArrowDown, ArrowUp, Bold, ChevronDown, ImagePlus, Images, Italic, MessageSquareShare, Trash2, Underline, Upload } from "lucide-react"
import analytics from "@/lib/analytics"
import { useIntl } from "react-intl"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { Hint, Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { ChatPhotoPicker, useChatPhotoSource } from "@/components/chat/attachments/ChatPhotoPicker"
import { ComposerEmojiPicker } from "@/components/post/ComposerEmojiPicker"
import { MediaLibraryButton } from "@/components/post/MediaLibraryButton"
import { MEDIA_ACCEPT } from "@/components/post/MediaUploadButton"
import { applyStyle, insertText } from "@/components/post/composerTextInput"
import { accountCharHardLimit, strictestTextLimit } from "@/components/post/sessionPostLimits"
import type { MediaTarget } from "@/lib/networkLimits"
import { postLength } from "@/lib/postLength"
import { cn } from "@/lib/utils"
import type { UnicodeStyle } from "@/lib/unicodeFormat"
import type { AttachedMedia } from "@/services/mediaLibrary"
import type { PostMedia } from "@/types/post"
import type { ConnectorResponse } from "@/types/connector"
import type { PartPlacement } from "@/services/media"
import type { ChatPhoto } from "@/types/session"
import { useAttachmentDrop } from "@/components/chat/attachments/useAttachmentDrop"

/**
 * One part of a post — the post itself, a thread part, a comment — as a card:
 * its text, under it the part's own bar (media, AI image,
 * B/I/U, emoji, its count) and beside it a rail (move, delete, wait). Below a
 * 30rem card (the Studio chat's post card, a phone) the labels give way to
 * their icons and the rail becomes a row on the card's top line.
 */
export function PartCard({
  header,
  children,
  tools,
  counter,
  rail,
  onFiles,
  picked,
  className,
  ...rest
}: {
  /** The card's top line, left: the account, "Comment on post 1". */
  header?: ReactNode
  /** The text field and the media under it. */
  children: ReactNode
  /** The bar's tools, left. */
  tools?: ReactNode
  /** The bar's count, right. */
  counter?: ReactNode
  /** Move, delete and wait: a column beside the card, a row on its top line when narrow. */
  rail?: ReactNode
  /**
   * Files dropped on the card from the desktop, or pasted into it (a screenshot's
   * Cmd+V), go where its "Media ▾" Upload puts them — the chat input's own
   * drop (`useAttachmentDrop`). Unset (no media here, or it is shut): the browser's.
   */
  onFiles?: (files: File[]) => void
  /** The part the assistant works on alone: its card is outlined. */
  picked?: boolean
  className?: string
} & { [data: `data-${string}`]: string | number | undefined }) {
  const drop = useAttachmentDrop(onFiles ?? ignoreFiles, !!onFiles)
  const card = useRef<HTMLDivElement>(null)
  // Picked below the fold, the card comes into view, so its change is seen.
  useEffect(() => {
    if (picked) card.current?.scrollIntoView({ block: "nearest", behavior: "smooth" })
  }, [picked])
  return (
    <div
      ref={card}
      data-part-card=""
      data-picked={picked || undefined}
      data-drop-active={drop.isDragging || undefined}
      className={cn("@container/part group/part min-w-0", className)}
      {...drop.handlers}
      {...rest}
    >
      <div className={cn("grid grid-cols-[minmax(0,1fr)_auto] grid-rows-[auto_1fr_auto]", rail && "gap-x-1.5")}>
        {/* The card's box, under its cells: wide, it holds the text and the bar
            and leaves the rail beside it; narrow, the rail's row too. */}
        <div
          aria-hidden="true"
          className={cn(
            "pointer-events-none col-start-1 row-start-1 row-end-4 rounded-lg border border-line2 bg-card transition-colors group-focus-within/part:border-ring/50 @max-[30rem]/part:col-end-3",
            picked && "border-spot-text ring-1 ring-spot-text group-focus-within/part:border-spot-text",
            drop.isDragging && "border-dashed border-spot-text bg-panel group-focus-within/part:border-spot-text",
          )}
        />
        {header ? (
          <div className="relative col-start-1 row-start-1 flex min-w-0 items-center gap-1.5 px-3 pt-2.5 text-sm @max-[30rem]/part:pt-2">
            {header}
          </div>
        ) : null}
        <div
          data-part-body=""
          className={cn(
            "relative col-start-1 row-start-2 min-w-0 px-3 pb-2 @max-[30rem]/part:col-end-3",
            header ? "pt-1.5 @max-[30rem]/part:pt-1" : "pt-2.5",
            // Narrow, the rail's row stands over the text: it takes the top gap.
            !header && rail && "@max-[30rem]/part:pt-0",
          )}
        >
          {children}
        </div>
        <div
          data-testid="part-bar"
          className={cn(
            "relative col-start-1 row-start-3 flex min-w-0 flex-wrap items-center gap-0.5 border-t border-line2/60 px-1.5 py-1 @max-[30rem]/part:col-end-3",
            // The narrowest card (a phone's chat panel) keeps its 32px targets:
            // the count takes its own line when the tools fill this one.
            "@max-[20rem]/part:px-1",
          )}
        >
          <div className="flex min-w-0 flex-wrap items-center gap-0.5">{tools}</div>
          <div className="ml-auto shrink-0 pl-1">{counter}</div>
        </div>
        {rail ? (
          <div
            data-testid="part-rail"
            className="col-start-2 row-start-1 row-end-4 flex flex-col items-center gap-0.5 pt-1 @max-[30rem]/part:relative @max-[30rem]/part:row-end-2 @max-[30rem]/part:flex-row @max-[30rem]/part:self-start @max-[30rem]/part:pr-1"
          >
            {rail}
          </div>
        ) : null}
      </div>
    </div>
  )
}

function ignoreFiles() {}

/** A label that gives way to its icon on a narrow card (its tooltip still names it). */
export const PART_NARROW_LABEL = "@max-[30rem]/part:sr-only"

/** Its text box, or the first card's left in `scope`, for focus to land on. */
function focusCardText(card: Element | null, scope: Element) {
  const box = (card?.isConnected ? card : null)?.querySelector("[data-part-body] textarea")
    ?? scope.querySelector("[data-part-body] textarea")
  if (box instanceof HTMLElement) box.focus()
}

/**
 * Removing a card takes its focused trash with it: focus goes to the text of
 * the card before it (else after it, else the first one left — a lone part
 * turned back into a single post).
 */
function focusAfterRemove(from: Element | null) {
  const card = from?.closest("[data-part-card]")
  if (!card) return
  const list = card.closest('[role="dialog"], [data-part-list]') ?? document.body
  const outer = list.parentElement ?? document.body
  const cards = [...list.querySelectorAll("[data-part-card]")]
  const index = cards.indexOf(card)
  const near = cards[index - 1] ?? cards[index + 1] ?? null
  requestAnimationFrame(() => focusCardText(near, list.isConnected ? list : outer))
}

/**
 * A move keeps focus on the card's arrow just used — or its other arrow, once
 * the card reaches an end and this one is disabled.
 */
function focusAfterMove(from: Element | null, dir: -1 | 1) {
  const card = from?.closest("[data-part-card]")
  if (!card) return
  requestAnimationFrame(() => {
    if (!card.isConnected) return
    const pick = (d: number) => card.querySelector<HTMLButtonElement>(`[data-part-move="${d}"]`)
    const same = pick(dir)
    const target = same && !same.disabled ? same : pick(-dir)
    if (target && !target.disabled) target.focus()
    else focusCardText(card, card)
  })
}

/** A rail button: an icon, its name in a tooltip. */
export function PartRailButton({
  label, onClick, disabled, children, className, testId, moveDir,
}: {
  label: string
  onClick: (event: MouseEvent<HTMLButtonElement>) => void
  disabled?: boolean
  children: ReactNode
  className?: string
  testId?: string
  /** An arrow's direction, for focus to find it after a move. */
  moveDir?: -1 | 1
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span className="inline-flex">
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            aria-label={label}
            data-testid={testId}
            data-part-move={moveDir}
            disabled={disabled}
            onClick={onClick}
            className={cn("text-muted-foreground hover:text-foreground", className)}
          >
            {children}
          </Button>
        </span>
      </TooltipTrigger>
      <TooltipContent>{label}</TooltipContent>
    </Tooltip>
  )
}

/** ↑ and ↓ on the rail. */
export function PartMoveButtons({
  part, isFirst, isLast, disabled, onMove,
}: {
  /** The part's number, from 1. */
  part: number
  isFirst: boolean
  isLast: boolean
  disabled?: boolean
  onMove: (dir: -1 | 1) => void
}) {
  const { formatMessage } = useIntl()
  return (
    <>
      <PartRailButton
        label={formatMessage({ id: "post_studio.thread.move_up", defaultMessage: "Move part {part} up" }, { part })}
        disabled={disabled || isFirst}
        moveDir={-1}
        onClick={(event) => {
          const from = event.currentTarget
          onMove(-1)
          focusAfterMove(from, -1)
        }}
      >
        <ArrowUp className="size-4" />
      </PartRailButton>
      <PartRailButton
        label={formatMessage({ id: "post_studio.thread.move_down", defaultMessage: "Move part {part} down" }, { part })}
        disabled={disabled || isLast}
        moveDir={1}
        onClick={(event) => {
          const from = event.currentTarget
          onMove(1)
          focusAfterMove(from, 1)
        }}
      >
        <ArrowDown className="size-4" />
      </PartRailButton>
    </>
  )
}

/**
 * The rail's trash: a part with nothing in it goes at once; one with text or
 * media asks first, since its words and files go with it.
 */
export function PartRemoveButton({
  label, confirmTitle, confirmNote, hasContent, disabled, onRemove, testId = "part-remove",
}: {
  label: string
  /** The question the confirm asks ("Delete part 2?"). */
  confirmTitle: string
  /** The line under it; a part's "Its text and media go too." by default. */
  confirmNote?: string
  hasContent: boolean
  disabled?: boolean
  onRemove: () => void
  testId?: string
}) {
  const { formatMessage } = useIntl()
  const [open, setOpen] = useState(false)
  const trigger = useRef<HTMLButtonElement>(null)
  const removed = useRef(false)
  const icon = <Trash2 className="size-4" />
  if (!hasContent) {
    return (
      <PartRailButton
        label={label}
        disabled={disabled}
        testId={testId}
        className="hover:text-block-text"
        onClick={(event) => {
          focusAfterRemove(event.currentTarget)
          onRemove()
        }}
      >
        {icon}
      </PartRailButton>
    )
  }
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <Tooltip>
        <TooltipTrigger asChild>
          <PopoverTrigger asChild>
            <Button
              ref={trigger}
              type="button"
              variant="ghost"
              size="icon-sm"
              aria-label={label}
              data-testid={testId}
              disabled={disabled}
              className="text-muted-foreground hover:text-block-text"
            >
              {icon}
            </Button>
          </PopoverTrigger>
        </TooltipTrigger>
        <TooltipContent>{label}</TooltipContent>
      </Tooltip>
      <PopoverContent
        align="end"
        className="w-60 p-3"
        data-testid="part-remove-confirm"
        // Removed, the trash is gone: focus goes to a card's text instead.
        onCloseAutoFocus={(event) => {
          if (removed.current) event.preventDefault()
          removed.current = false
        }}
      >
        <p className="text-sm font-medium text-foreground">{confirmTitle}</p>
        <p className="mt-0.5 text-xs text-muted-foreground">
          {confirmNote ?? formatMessage({ id: "composer.part.remove_note", defaultMessage: "Its text and media go too." })}
        </p>
        <div className="mt-3 flex justify-end gap-2">
          <Button type="button" variant="ghost" size="sm" className="h-8" onClick={() => setOpen(false)}>
            {formatMessage({ id: "composer.part.remove_cancel", defaultMessage: "Keep" })}
          </Button>
          <Button
            type="button"
            variant="danger"
            size="sm"
            className="h-8"
            data-testid="part-remove-confirm-button"
            onClick={() => {
              removed.current = true
              focusAfterRemove(trigger.current)
              setOpen(false)
              onRemove()
            }}
          >
            {formatMessage({ id: "composer.part.remove_confirm", defaultMessage: "Remove" })}
          </Button>
        </div>
      </PopoverContent>
    </Popover>
  )
}

type LimitConnector = Pick<ConnectorResponse, "platform"> & Partial<Pick<ConnectorResponse, "text_limits">>

/**
 * The part's "n / limit": the tightest destination's count against what it is
 * written for (its `text_limits.limit`), amber past that, red past what it
 * refuses — as the composer's per-channel counters read. No destination: the
 * count alone.
 */
export function PartCounter({
  text, connectors, platform,
}: {
  text: string
  connectors: readonly (LimitConnector | undefined)[]
  /** With no destination, the network the text is counted in. */
  platform?: string | null
}) {
  const { formatNumber, formatMessage } = useIntl()
  const soft = strictestTextLimit(connectors, [text], accountCharHardLimit)
  const hard = strictestTextLimit(connectors, [text])
  const count = soft?.count ?? postLength(platform ?? null, text)
  const limit = soft?.limit ?? null
  const tone = hard && hard.count > hard.limit ? "over" : limit !== null && count > limit ? "long" : "ok"
  return (
    <span
      data-testid="part-counter"
      data-tone={tone}
      aria-label={limit !== null
        ? formatMessage({ id: "composer.part.count_of_limit", defaultMessage: "{count, number} of {limit, number} characters" }, { count, limit })
        : formatMessage({ id: "post_card.symbols", defaultMessage: "{count, plural, one {# character} other {# characters}}" }, { count })}
      className={cn(
        "ltr-run px-1.5 text-xs tabular-nums",
        tone === "over" ? "font-medium text-block-text" : tone === "long" ? "text-wait-text" : "text-muted-foreground",
      )}
    >
      {limit !== null ? `${formatNumber(count)} / ${formatNumber(limit)}` : formatNumber(count)}
    </span>
  )
}

const isMac = () => typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform)

/** The text box of the card `from` sits in: B/I/U and an emoji go into it. */
function cardTextBox(from: Element | null): HTMLTextAreaElement | null {
  const box = from?.closest("[data-part-card]")?.querySelector("[data-part-body] textarea")
  return box instanceof HTMLTextAreaElement && !box.disabled && !box.readOnly ? box : null
}

/**
 * B · I · U and emoji on the card's own text (Unicode look-alike letters, as
 * no network takes formatting). `shortcuts`: the composer modal, where ⌘B/I/U
 * work in its text boxes — the tooltips name them there.
 */
export function PartFormatTools({
  disabled, shortcuts = false,
}: {
  disabled?: boolean
  shortcuts?: boolean
}) {
  const intl = useIntl()
  const mod = isMac() ? "⌘" : "Ctrl+"
  const formatNote = intl.formatMessage({ id: "composer.toolbar.format_note", defaultMessage: "Uses Unicode look-alike letters: they count as more characters on X and read worse in screen readers." })
  const buttons: { kind: UnicodeStyle; label: string; key: string; Icon: typeof Bold }[] = [
    { kind: "bold", label: intl.formatMessage({ id: "composer.toolbar.bold", defaultMessage: "Bold" }), key: "B", Icon: Bold },
    { kind: "italic", label: intl.formatMessage({ id: "composer.toolbar.italic", defaultMessage: "Italic" }), key: "I", Icon: Italic },
    { kind: "underline", label: intl.formatMessage({ id: "composer.toolbar.underline", defaultMessage: "Underline" }), key: "U", Icon: Underline },
  ]
  // Read in the handlers only: where in the page this card's tools are.
  const anchor = useRef<HTMLSpanElement>(null)
  return (
    <span ref={anchor} className="contents">
      {buttons.map(({ kind, label, key, Icon }) => (
        <Tooltip key={kind}>
          <TooltipTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              disabled={disabled}
              aria-label={label}
              aria-keyshortcuts={shortcuts ? (isMac() ? `Meta+${key}` : `Control+${key}`) : undefined}
              data-testid={`composer-format-${kind}`}
              // Keep the selection in the text box the style is for.
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => {
                const box = cardTextBox(anchor.current)
                if (box) applyStyle(box, kind)
              }}
              className="text-muted-foreground hover:text-foreground"
            >
              <Icon className="size-4" />
            </Button>
          </TooltipTrigger>
          <TooltipContent className="max-w-60">
            <p className="font-medium">{shortcuts ? `${label} (${mod}${key})` : label}</p>
            <p className="opacity-80">{formatNote}</p>
          </TooltipContent>
        </Tooltip>
      ))}
      <ComposerEmojiPicker
        disabled={disabled}
        onPick={(emoji) => {
          const box = cardTextBox(anchor.current)
          if (box) insertText(box, emoji)
        }}
      />
    </span>
  )
}

/** The thin rule between the bar's media tools and its text tools. */
export function PartBarDivider() {
  return <span className="mx-1 h-5 w-px shrink-0 bg-line2 @max-[20rem]/part:mx-0.5" aria-hidden="true" />
}

/** A menu item past Upload, library and chat (a chat card's Generate with AI…): run once the menu has closed. */
export interface PartMediaExtra {
  testId: string
  icon: ReactNode
  label: string
  disabled?: boolean
  /** Why it is shut, on its item. */
  hint?: string | null
  onSelect: () => void
}

/**
 * The one media control of a post, a part and a chat card, "Media ▾":
 * Upload media, or From library (the library dialog opens on the part as an upload
 * lands, `placement`), From this chat (`chat`), then the caller's `extras`. With
 * media on the part its count stands beside the label.
 */
export function PartMediaMenu({
  onFiles, mediaCount, maxMedia, pending = 0, disabled, tooltip, onPickStart, onLogin, library, chat, extras, open, onOpenChange,
}: {
  /** The menu held open by its caller (a composer opened on its media step); unset, its own. */
  open?: boolean
  onOpenChange?: (open: boolean) => void
  onFiles: (files: File[]) => void
  mediaCount: number
  maxMedia: number
  /** Uploads still running: they hold places the count does not show yet. */
  pending?: number
  disabled?: boolean
  /** Why it is shut, or what it takes. */
  tooltip?: string
  /** Right before the native file picker opens (a card that collapses on blur keeps open). */
  onPickStart?: () => void
  /** A guest: Upload asks to log in, and the library and chat are not offered. */
  onLogin?: () => void
  /** From library: unset, the menu offers Upload alone. */
  library?: {
    postId: string | null
    ensurePostId: () => Promise<string>
    placement?: PartPlacement
    media: PostMedia[]
    platforms: MediaTarget[]
    surface?: string
    sessionId?: string
    onAttached: (media: AttachedMedia[]) => void
  }
  /** From this chat: a photo of the chat that holds this post onto this part. Unset (or the chat has none), not offered. */
  chat?: {
    postId: string
    /** The part's own media and its pick; unset, the photo goes to the chat's post itself. */
    media?: PostMedia[]
    /** A single post's media, not a part's. */
    whole?: boolean
    pick?: (photo: ChatPhoto) => Promise<boolean>
    /** Why it waits (a part not written yet); a running turn shuts it by itself. */
    shut?: string | null
  }
  extras?: PartMediaExtra[]
}) {
  const intl = useIntl()
  const fileRef = useRef<HTMLInputElement>(null)
  const [chatOpen, setChatOpen] = useState(false)
  // The picker opens once the menu has closed: its closing would take the focus back and shut it.
  const afterCloseRef = useRef<(() => void) | null>(null)
  const chatSource = useChatPhotoSource(onLogin ? undefined : chat?.postId)
  const chatShut = chat?.shut ?? (chatSource?.busy
    ? intl.formatMessage({ id: "chat.attach.wait_for_agent", defaultMessage: "Available when the agent finishes" })
    : null)
  const [libraryOpen, setLibraryOpen] = useState(false)
  const freePlaces = Math.max(0, maxMedia - mediaCount - pending)
  const label = intl.formatMessage({ id: "composer.toolbar.media", defaultMessage: "Media" })
  const menu = (
      <DropdownMenu open={open} onOpenChange={onOpenChange}>
        <Tooltip>
          <TooltipTrigger asChild>
            <span className="inline-flex">
              <DropdownMenuTrigger asChild>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  data-testid="composer-media-menu"
                  aria-label={mediaCount > 0 ? `${label} ${mediaCount}/${maxMedia}` : label}
                  disabled={disabled || (freePlaces <= 0 && !extras?.length)}
                  className="h-8 gap-1.5 px-2 text-xs text-muted-foreground hover:text-foreground has-[>svg]:px-2"
                >
                  <ImagePlus className="size-4" aria-hidden="true" />
                  <span data-media-label="" className={PART_NARROW_LABEL}>{label}</span>
                  {/* Past the cap (a Reel holding two photos: 2/1) it reads as the
                      character counters do over their limit. */}
                  {mediaCount > 0 && (
                    <span
                      data-testid="composer-media-count"
                      data-over={mediaCount > maxMedia || undefined}
                      className={cn("ltr-run tabular-nums", mediaCount > maxMedia && "font-medium text-block-text")}
                    >
                      {mediaCount}/{maxMedia}
                    </span>
                  )}
                  <ChevronDown className="size-3.5 opacity-60 @max-[20rem]/part:hidden" aria-hidden="true" />
                </Button>
              </DropdownMenuTrigger>
            </span>
          </TooltipTrigger>
          {tooltip ? <TooltipContent>{tooltip}</TooltipContent> : null}
        </Tooltip>
        <DropdownMenuContent
          align="start"
          className="min-w-44"
          onCloseAutoFocus={(event) => {
            const action = afterCloseRef.current
            afterCloseRef.current = null
            if (!action) return
            event.preventDefault()
            action()
          }}
        >
          <DropdownMenuItem
            data-testid="composer-media-upload"
            disabled={!onLogin && freePlaces <= 0}
            onSelect={() => {
              if (onLogin) return onLogin()
              onPickStart?.()
              fileRef.current?.click()
            }}
          >
            <Upload className="size-4" />
            {intl.formatMessage({ id: "posts.card.upload_media", defaultMessage: "Upload media" })}
          </DropdownMenuItem>
          {library && !onLogin && (
            <DropdownMenuItem
              data-testid="composer-media-library"
              disabled={freePlaces <= 0}
              onSelect={() => {
                if (library.surface) analytics.capture("library_opened", { surface: library.surface })
                setLibraryOpen(true)
              }}
            >
              <Images className="size-4" />
              {intl.formatMessage({ id: "composer.media.from_library", defaultMessage: "From library" })}
            </DropdownMenuItem>
          )}
          {chat && chatSource && (
            <Hint content={chatShut}>
              {/* A disabled item takes no pointer: the span carries its tooltip. */}
              <span className="block">
                <DropdownMenuItem
                  data-testid="composer-media-chat"
                  disabled={!!chatShut}
                  onSelect={() => { afterCloseRef.current = () => setChatOpen(true) }}
                >
                  <MessageSquareShare className="size-4" />
                  {intl.formatMessage({ id: "chat.attach.from_chat", defaultMessage: "From this chat" })}
                </DropdownMenuItem>
              </span>
            </Hint>
          )}
          {extras?.map((extra) => (
            <Hint key={extra.testId} content={extra.hint ?? null}>
              {/* A disabled item takes no pointer: the span carries its tooltip. */}
              <span className="block" data-testid={`${extra.testId}-wrap`}>
                <DropdownMenuItem
                  data-testid={extra.testId}
                  disabled={extra.disabled}
                  onSelect={() => { afterCloseRef.current = extra.onSelect }}
                >
                  {extra.icon}
                  {extra.label}
                </DropdownMenuItem>
              </span>
            </Hint>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>
  )
  return (
    <>
      <input
        ref={fileRef}
        data-testid="media-file-input"
        type="file"
        accept={MEDIA_ACCEPT}
        multiple
        className="hidden"
        onChange={(event) => {
          const files = Array.from(event.target.files ?? [])
          event.target.value = ""
          if (files.length > 0) onFiles(files)
        }}
      />
      {chat && chatSource ? (
        <ChatPhotoPicker
          postId={chat.postId}
          part={chat.pick && chat.media ? { media: chat.media, whole: chat.whole, pick: chat.pick } : undefined}
          open={chatOpen}
          onOpenChange={setChatOpen}
        >
          {menu}
        </ChatPhotoPicker>
      ) : menu}
      {library && !onLogin && (
        <MediaLibraryButton
          postId={library.postId}
          ensurePostId={library.ensurePostId}
          placement={library.placement}
          freePlaces={freePlaces}
          media={library.media}
          platforms={library.platforms}
          surface={library.surface}
          sessionId={library.sessionId}
          onAttached={library.onAttached}
          dialogOpen={libraryOpen}
          onDialogOpenChange={setLibraryOpen}
        />
      )}
    </>
  )
}

/**
 * The line from part 1 down to a later card (the composer modal's cards, off
 * the avatar rail): an elbow into the card, and on past it while more follow.
 */
export function PartConnector({ last }: { last: boolean }) {
  return (
    <>
      <span aria-hidden="true" className="pointer-events-none absolute -top-3 left-2.5 h-8 w-3 rounded-bl-lg border-b border-l border-line2" />
      {!last && <span aria-hidden="true" className="pointer-events-none absolute top-5 bottom-0 left-2.5 border-l border-line2" />}
    </>
  )
}
