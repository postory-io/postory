"use client"

import { VideoPlayer } from "@/components/ui/video-player"
import { ChevronLeft, ChevronRight, Loader2, MoreHorizontal, Trash2, X } from "lucide-react"
import { useEffect, useRef, useState, type CSSProperties, type MouseEvent, type ReactNode, type Ref, type TouchEvent } from "react"
import { useIntl } from "react-intl"

import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { Hint } from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"

import { AudioPlayer } from "./audio"

/** One picture, video or audio file the viewer shows. */
export interface ViewerItem {
  key: string
  url: string
  video?: boolean
  /** An audio file: its player in place of a picture (its name is `alt`). */
  audio?: { durationSeconds?: number | null }
  alt: string
  /** A video's still before it plays. */
  poster?: string | null
  /** Its size when known: it is fitted at once, else once it loads. */
  width?: number | null
  height?: number | null
}

/** A round icon in the viewer's header (Download, Delete, ⋯): its words in the tooltip and as its name. */
export const VIEWER_TOOL = "size-9 rounded-full text-dim hover:bg-muted hover:text-ink [@media(hover:none)]:size-10"

export function ViewerTool({ label, hint, onClick, disabled, testId, danger, children, describedBy }: {
  label: string
  /** The tooltip when it says more than the name (why it waits). */
  hint?: string | null
  onClick: () => void
  disabled?: boolean
  testId?: string
  danger?: boolean
  children: ReactNode
  describedBy?: string
}) {
  return (
    <Hint content={hint || label}>
      {/* A disabled button takes no hover: the span carries the hint. */}
      <span className="inline-flex">
        <Button type="button" variant="ghost" size="icon" className={cn(VIEWER_TOOL, danger && "hover:text-danger")} disabled={disabled}
          aria-label={label} aria-describedby={describedBy} data-testid={testId} onClick={onClick}>
          {children}
        </Button>
      </span>
    </Hint>
  )
}

/**
 * Delete in the viewer's header, one look everywhere: a trash icon — one way to delete: it deletes; two (from the chat,
 * everywhere): its menu holds both. `waitHint`: why it waits (a turn runs), shown as its tooltip while disabled.
 */
export function ViewerDeleteTool({ label, options, disabled, busy, waitHint, testId }: {
  label: string
  options: { label: string; onSelect: () => void; testId: string }[]
  disabled?: boolean
  busy?: boolean
  waitHint?: string | null
  testId: string
}) {
  const icon = busy ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <Trash2 className="size-4" aria-hidden />
  if (options.length === 1) {
    return (
      <ViewerTool label={options[0].label} hint={disabled ? waitHint : null} danger disabled={disabled || busy} testId={options[0].testId} onClick={options[0].onSelect}>
        {icon}
      </ViewerTool>
    )
  }
  return (
    <DropdownMenu>
      <Hint content={disabled && waitHint ? waitHint : label}>
        <span className="inline-flex">
          <DropdownMenuTrigger asChild>
            <Button type="button" variant="ghost" size="icon" className={cn(VIEWER_TOOL, "hover:text-danger")} disabled={disabled || busy} aria-label={label} data-testid={testId}>
              {icon}
            </Button>
          </DropdownMenuTrigger>
        </span>
      </Hint>
      <DropdownMenuContent align="end" className="min-w-48 [&_[role=menuitem]]:min-h-10">
        {options.map((option) => (
          <DropdownMenuItem key={option.testId} variant="destructive" data-testid={option.testId} onSelect={option.onSelect}>
            <Trash2 className="size-4" aria-hidden />{option.label}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

/**
 * One of the viewer's other actions, in its ⋯ menu (only the most important action is a button —
 * "…"). `note`: a short line under it (why it waits).
 */
export function ViewerMenuItem({ icon, label, note, onSelect, disabled, testId }: {
  icon: ReactNode
  label: string
  note?: string | null
  onSelect: () => void
  disabled?: boolean
  testId?: string
}) {
  return (
    <DropdownMenuItem data-testid={testId} disabled={disabled} onSelect={onSelect} className={cn("gap-2", note && "items-start")}>
      <span className={cn("flex shrink-0 [&_svg]:size-4", note && "mt-0.5")}>{icon}</span>
      <span className="flex min-w-0 flex-col">
        {label}
        {note && <span className="text-xs text-dim">{note}</span>}
      </span>
    </DropdownMenuItem>
  )
}

/** The ⋯ beside the main action: every other action of the file, one list. Alone (no main action) it says "More". */
function ViewerMore({ children, alone, testId }: { children: ReactNode; alone: boolean; testId: string }) {
  const intl = useIntl()
  const label = intl.formatMessage({ id: "media_viewer.more", defaultMessage: "More actions" })
  return (
    <DropdownMenu>
      {/* No tooltip: focus comes back here when the menu closes, and a tooltip shown then would take the next Esc. */}
      <DropdownMenuTrigger asChild>
        <Button type="button" variant="outline" size={alone ? "default" : "icon"} aria-label={label} data-testid={testId}
          className={alone ? "h-9 w-full" : "size-9 shrink-0"}>
          <MoreHorizontal className="size-4" aria-hidden />
          {alone && intl.formatMessage({ id: "media_viewer.more_short", defaultMessage: "More" })}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" side="top" className="min-w-60 max-w-80 [&_[role=menuitem]]:min-h-10">
        {children}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

/** An arrow key belongs to what has focus when that is a field or a video (its controls seek). */
function ownsArrows(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  return !!target.closest("[data-video-player]") || target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT", "VIDEO"].includes(target.tagName)
}

/**
 * The file fitted whole into the stage — scaled up or down to the stage's size in its own shape, so a small picture is
 * never shown small: its width the smaller of the stage's width and the stage's height × its ratio (`cq` units of the
 * stage). Its ratio from its known size, else read once it loads (hidden until then).
 */
function FittedMedia({ item, videoRef, autoPlay, loop }: { item: ViewerItem; videoRef?: Ref<HTMLVideoElement>; autoPlay?: boolean; loop?: boolean }) {
  const known = item.width && item.height ? item.width / item.height : null
  const [measured, setMeasured] = useState<{ key: string; ratio: number } | null>(null)
  const ratio = known ?? (measured?.key === item.key ? measured.ratio : null)
  const fit: CSSProperties | undefined = ratio ? { width: `min(100cqw, calc(100cqh * ${ratio.toFixed(4)}))`, aspectRatio: String(ratio) } : undefined
  if (item.audio) {
    return (
      <div className="w-full max-w-md" data-testid="media-viewer-audio">
        <AudioPlayer key={item.url} src={item.url} name={item.alt} durationSeconds={item.audio.durationSeconds} variant="stage" />
      </div>
    )
  }
  if (item.video) {
    return (
      <VideoPlayer
        ref={videoRef}
        key={item.url}
        src={item.url}
        poster={item.poster ?? undefined}
        controls
        autoPlay={autoPlay}
        loop={loop}
        playsInline
        preload="metadata"
        aria-label={item.alt}
        wrapperClassName={cn("shrink-0", !ratio && "max-h-full")}
        wrapperStyle={fit}
        onLoadedMetadata={(event) => {
          const video = event.currentTarget
          if (video.videoWidth && video.videoHeight) setMeasured({ key: item.key, ratio: video.videoWidth / video.videoHeight })
        }}
        className={cn("block bg-black object-contain", ratio ? "size-full" : "max-h-full max-w-full")}
        data-testid="media-viewer-video"
      />
    )
  }
  return (
    // eslint-disable-next-line @next/next/no-img-element -- a storage or local file, shown as it is
    <img
      key={item.url}
      src={item.url}
      alt={item.alt}
      style={fit}
      onLoad={(event) => {
        const img = event.currentTarget
        if (img.naturalWidth && img.naturalHeight) setMeasured({ key: item.key, ratio: img.naturalWidth / img.naturalHeight })
      }}
      className={cn("block shrink-0 select-none object-contain", !ratio && "max-h-full max-w-full opacity-0")}
      data-testid="media-viewer-image"
    />
  )
}

/** A phone held upright: the file large, its details scrolling under it, the close button and the actions always in view. */
const UPRIGHT = {
  window: "max-md:[@media(min-height:35rem)]:grid-rows-[auto_46dvh_minmax(0,1fr)_auto] max-md:[@media(min-height:35rem)]:overflow-hidden",
  details: "max-md:[@media(min-height:35rem)]:overflow-y-auto max-md:[@media(min-height:35rem)]:overscroll-contain",
}

const ARROW = "absolute top-1/2 z-10 flex size-11 -translate-y-1/2 cursor-pointer items-center justify-center rounded-full bg-white/10 text-white backdrop-blur-sm transition-colors hover:bg-white/20 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/80"
/** Previous and next lie on the picture itself on a phone and a tablet: dark, so they read on a light one too. */
const STEP = cn(ARROW, "max-md:bg-black/50 max-md:hover:bg-black/60 pointer-coarse:bg-black/50 pointer-coarse:hover:bg-black/60")

interface MediaViewerDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** Focus back to a persistent opener when a transient one (a menu item) opened it. */
  onCloseAutoFocus?: (event: Event) => void
  title: ReactNode
  /** One short line under the title: what the file is (its kind, size, length). */
  subtitle?: ReactNode
  /** For screen readers: what this window shows. */
  description: string
  /** What it shows; several: ← → and the arrows step through them, "2 / 5" on the stage. */
  items: ViewerItem[]
  index: number
  onIndexChange?: (index: number) => void
  videoRef?: Ref<HTMLVideoElement>
  autoPlay?: boolean
  loop?: boolean
  /** Round icons beside the close button (Download, Delete). */
  tools?: ReactNode
  /** Everything about the file, in the side panel's scrolled middle. */
  details?: ReactNode
  /** The one main action at the panel's foot (Create, Add to post): a button as wide as the row. */
  primary?: ReactNode
  /** Every other action, as `ViewerMenuItem`s in the ⋯ beside it. */
  more?: ReactNode
  /** A short line under the actions (why one waits). */
  footnote?: ReactNode
  /** Windows opened from it (a confirm, a change). */
  children?: ReactNode
  /** Kept out of session recordings: a chat's files on its public page. */
  noCapture?: boolean
  testId?: string
}

/**
 * The one window every photo, video and audio file opens in — Media, the chat's cards and files, the chat's Media tab,
 * the composer's attachments, a post's media: one standard viewer, the file shown large. The whole page: the file fitted as large as it fits on a dark stage, and — when there
 * is anything to say or do — a panel beside it (under it on a phone): the title and its round icons (Download, Delete,
 * close) on top, the details in the middle, the actions at the foot. A click on the stage around the file closes it,
 * as Esc does.
 */
export function MediaViewerDialog({
  open, onOpenChange, onCloseAutoFocus, title, subtitle, description, items, index, onIndexChange, videoRef, autoPlay, loop,
  tools, details, primary, more, footnote, children, noCapture = false, testId = "media-viewer",
}: MediaViewerDialogProps) {
  const intl = useIntl()
  const count = items.length
  const at = Math.min(Math.max(index, 0), Math.max(count - 1, 0))
  const several = count > 1 && !!onIndexChange
  const item = items[at]
  const panel = !!(details || primary || more)
  useEffect(() => {
    if (!open || !several || !onIndexChange) return
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || ownsArrows(event.target)) return
      if (event.key === "ArrowLeft") onIndexChange((at - 1 + count) % count)
      else if (event.key === "ArrowRight") onIndexChange((at + 1) % count)
      else return
      event.preventDefault()
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [open, several, at, count, onIndexChange])
  const close = () => onOpenChange(false)
  // The stage around the file is outside it: a click there closes, as one outside the window does.
  const onBackdrop = (event: MouseEvent<HTMLElement>) => {
    if (event.target instanceof HTMLElement && event.target.hasAttribute("data-viewer-backdrop")) close()
  }
  const closeLabel = intl.formatMessage({ id: "common.close", defaultMessage: "Close" })
  const step = (by: -1 | 1) => onIndexChange?.((at + by + count) % count)
  // A finger drawn across the stage steps too. Not from a control (a video's seek bar), nor while the page is zoomed in.
  const swipe = useRef<{ x: number; y: number } | null>(null)
  const onSwipeStart = (event: TouchEvent<HTMLElement>) => {
    const onControl = event.target instanceof Element && !!event.target.closest("button, input, [role=slider]")
    const zoomed = (window.visualViewport?.scale ?? 1) > 1.05
    swipe.current = event.touches.length === 1 && !onControl && !zoomed
      ? { x: event.touches[0].clientX, y: event.touches[0].clientY }
      : null
  }
  const onSwipeEnd = (event: TouchEvent<HTMLElement>) => {
    const from = swipe.current
    swipe.current = null
    const to = event.changedTouches[0]
    if (!from || !to) return
    const across = to.clientX - from.x
    if (Math.abs(across) > 48 && Math.abs(across) > 1.5 * Math.abs(to.clientY - from.y)) step(across < 0 ? 1 : -1)
  }
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        showCloseButton={false}
        data-testid={testId}
        data-layout={panel ? "panel" : "stage"}
        // The window itself takes focus: the first control would be a video's, which takes ← → to seek, or a button
        // whose tooltip would open.
        onOpenAutoFocus={(event) => {
          event.preventDefault()
          if (event.currentTarget instanceof HTMLElement) event.currentTarget.focus()
        }}
        onCloseAutoFocus={onCloseAutoFocus}
        className={cn(
          noCapture && "ph-no-capture",
          // The whole page, edge to edge: no margin, border or rounded corners ("…").
          "inset-0 top-0 left-0 h-dvh max-h-none w-full max-w-none translate-x-0 translate-y-0 gap-0 overflow-hidden rounded-none border-0 bg-card p-0 shadow-none sm:max-w-none data-[state=closed]:zoom-out-[0.98] data-[state=open]:zoom-in-[0.98]",
          panel && UPRIGHT.window,
          panel
            ? "grid-cols-1 grid-rows-[auto_minmax(16rem,55dvh)_max-content_max-content] content-start overflow-y-auto md:content-stretch md:grid-cols-[minmax(0,1fr)_25rem] md:grid-rows-[auto_minmax(0,1fr)_auto] md:overflow-hidden"
            : "grid-cols-1 grid-rows-[auto_minmax(0,1fr)]",
        )}
      >
        <header className={cn("flex min-w-0 items-start gap-3 pb-3 pl-16 pr-5 pt-4", panel && "md:pl-5 md:col-start-2 md:row-start-1 md:border-l md:border-line2")}>
          <div className="min-w-0 flex-1 pt-1">
            <DialogTitle className="line-clamp-2 text-lg leading-snug [overflow-wrap:anywhere]" data-testid="media-viewer-title">
              {title}
            </DialogTitle>
            {subtitle && <p className="mt-0.5 truncate text-xs text-dim tabular-nums" data-testid="media-viewer-subtitle">{subtitle}</p>}
          </div>
          <div className="-mr-2 flex shrink-0 items-center gap-0.5" data-testid="media-viewer-tools">
            {tools}
          </div>
        </header>
        {/* Top left, over the file, on its own dark disc so it shows on any picture — and over the light
            header where that stands first (a phone, the stage alone): the arrows' 10% white disc vanished there. */}
        <Hint content={closeLabel}>
          <button type="button" className={cn(ARROW, "left-3 top-3 z-20 size-9 translate-y-0 bg-black/70 hover:bg-black/80 [@media(hover:none)]:size-10")} onClick={close}
            aria-label={closeLabel} data-testid="media-viewer-close">
            <X className="size-5" aria-hidden />
          </button>
        </Hint>
        <DialogDescription className="sr-only">{description}</DialogDescription>
        <div className={cn("relative min-h-0 min-w-0 bg-black", panel && "md:col-start-1 md:row-span-3 md:row-start-1")} data-testid="media-viewer-stage"
          onTouchStart={several ? onSwipeStart : undefined} onTouchEnd={several ? onSwipeEnd : undefined}>
          <div data-viewer-backdrop="" onClick={onBackdrop}
            className="absolute inset-0 flex items-center justify-center p-3 [container-type:size] sm:p-6">
            {item && <FittedMedia key={item.key} item={item} videoRef={videoRef} autoPlay={autoPlay} loop={loop} />}
          </div>
          {several && (
            <>
              <button type="button" className={cn(STEP, "left-3")} onClick={() => step(-1)} data-testid="media-viewer-previous"
                aria-label={intl.formatMessage({ id: "media_viewer.previous", defaultMessage: "Previous" })}>
                <ChevronLeft className="size-5" aria-hidden />
              </button>
              <button type="button" className={cn(STEP, "right-3")} onClick={() => step(1)} data-testid="media-viewer-next"
                aria-label={intl.formatMessage({ id: "media_viewer.next", defaultMessage: "Next" })}>
                <ChevronRight className="size-5" aria-hidden />
              </button>
              {/* At the top: a video's own controls hold the bottom edge. */}
              <p className="pointer-events-none absolute left-1/2 top-3 z-10 -translate-x-1/2 rounded-full bg-black/60 px-2.5 py-0.5 text-xs font-medium tabular-nums text-white"
                aria-live="polite" data-testid="media-viewer-position">
                {intl.formatMessage({ id: "media_viewer.position", defaultMessage: "{n} / {total}" }, { n: at + 1, total: count })}
              </p>
            </>
          )}
        </div>
        {panel && (
          <div className={cn("min-h-0 min-w-0 px-5 py-4 md:col-start-2 md:row-start-2 md:overflow-y-auto md:border-l md:border-line2", UPRIGHT.details)} data-testid="media-viewer-details">
            {details}
          </div>
        )}
        {panel && (primary || more) && (
          <div className="flex min-w-0 flex-col gap-2 border-t border-line2 px-5 py-4 max-md:py-3 max-md:pb-[max(0.75rem,env(safe-area-inset-bottom))] md:col-start-2 md:row-start-3 md:border-l">
            <div data-testid="media-viewer-actions" className="flex min-w-0 gap-2">
              {primary && (
                <div className="flex min-w-0 flex-1 [&>*]:w-full [&>span>*]:w-full [&_button]:h-9 [&_button]:w-full [&_button]:min-w-0">
                  {primary}
                </div>
              )}
              {more && <ViewerMore alone={!primary} testId={`${testId}-more`}>{more}</ViewerMore>}
            </div>
            {footnote}
          </div>
        )}
        {children}
      </DialogContent>
    </Dialog>
  )
}
