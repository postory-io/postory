"use client"

import { useCallback, useEffect, useRef, useState, type CSSProperties, type PointerEvent, type ReactNode } from "react"
import { ChevronLeft, ChevronRight } from "lucide-react"
import { useIntl } from "react-intl"
import { cn } from "@/lib/utils"
import { boxStyle, boxWidth, type MediaLayout } from "./mediaLayout"
import { scrolledBy, towardEnd } from "@/lib/direction"

export interface TileContext {
  mode: MediaLayout["mode"]
  /** The box is a fixed frame: the item sits whole in it (TikTok's 9:16). */
  contain: boolean
}

interface PostMediaLayoutProps {
  layout: MediaLayout
  /** How many items there are (a strip's and a frame's slides). */
  count: number
  radius: number
  gap: number
  /** One item's content, filling the box it is given (`size-full`). */
  renderTile: (index: number, context: TileContext) => ReactNode
  /** A stable React key per item. */
  keyOf?: (index: number) => string
  className?: string
  testId?: string
}

/** Drag-to-scroll for a sideways strip with a mouse; a touch scrolls natively. */
function useDragScroll() {
  const scrollRef = useRef<HTMLDivElement>(null)
  const dragging = useRef(false)
  const didDrag = useRef(false)
  const startX = useRef(0)
  const startScroll = useRef(0)
  const clickTarget = useRef<HTMLElement | null>(null)

  const onPointerDown = useCallback((e: PointerEvent) => {
    didDrag.current = false
    const el = scrollRef.current
    if (!el || e.button !== 0 || e.pointerType === "touch") return
    // Controls keep their clicks; the tile's own open button is the tile.
    if ((e.target as HTMLElement).closest("button:not([data-media-open]), video[controls], input, a")) return
    if (el.scrollWidth <= el.clientWidth) return
    dragging.current = true
    startX.current = e.clientX
    startScroll.current = el.scrollLeft
    clickTarget.current = e.target as HTMLElement
    el.setPointerCapture(e.pointerId)
  }, [])

  const onPointerMove = useCallback((e: PointerEvent) => {
    const el = scrollRef.current
    if (!dragging.current || !el) return
    const dx = e.clientX - startX.current
    if (Math.abs(dx) > 5) {
      didDrag.current = true
      el.style.scrollSnapType = "none"
      el.style.cursor = "grabbing"
    }
    if (didDrag.current) el.scrollLeft = startScroll.current - dx
  }, [])

  const onPointerUp = useCallback((e: PointerEvent) => {
    const el = scrollRef.current
    if (!dragging.current || !el) return
    dragging.current = false
    if (el.hasPointerCapture(e.pointerId)) el.releasePointerCapture(e.pointerId)
    el.style.scrollSnapType = ""
    el.style.cursor = ""
    const target = clickTarget.current
    clickTarget.current = null
    // The capture took the click: a press that did not drag clicks what it pressed.
    if (!didDrag.current && target) target.click()
  }, [])

  // A drag's own click opens nothing.
  const onClickCapture = useCallback((e: React.MouseEvent) => {
    if (didDrag.current && e.detail !== 0) {
      e.stopPropagation()
      e.preventDefault()
      didDrag.current = false
    }
  }, [])

  return { scrollRef, handlers: { onPointerDown, onPointerMove, onPointerUp, onPointerCancel: onPointerUp, onClickCapture } }
}

/** Whether a sideways box can scroll further left or right, kept as it scrolls or resizes. */
function useScrollEdges(ref: React.RefObject<HTMLDivElement | null>, count: number) {
  const [edges, setEdges] = useState({ left: false, right: false, index: 0 })
  const read = useCallback(() => {
    const el = ref.current
    if (!el) return
    const left = scrolledBy(el) > 2
    const right = scrolledBy(el) + el.clientWidth < el.scrollWidth - 2
    const index = el.clientWidth ? Math.round(scrolledBy(el) / el.clientWidth) : 0
    setEdges((prev) => (prev.left === left && prev.right === right && prev.index === index ? prev : { left, right, index }))
  }, [ref])
  useEffect(() => {
    read()
    const el = ref.current
    if (!el || typeof ResizeObserver === "undefined") return
    const observer = new ResizeObserver(read)
    observer.observe(el)
    return () => observer.disconnect()
  }, [read, ref, count])
  return { ...edges, read }
}

function ScrollArrows({ left, right, onStep, overlay }: { left: boolean; right: boolean; onStep: (dir: -1 | 1) => void; overlay?: boolean }) {
  const { formatMessage } = useIntl()
  const base = cn(
    "absolute top-1/2 z-10 flex size-8 -translate-y-1/2 cursor-pointer items-center justify-center rounded-full shadow-sm transition-opacity",
    "max-sm:hidden sm:opacity-0 sm:group-hover/strip:opacity-100 focus-visible:opacity-100",
    overlay ? "bg-white/85 text-black hover:bg-white" : "border border-border bg-background/95 text-foreground hover:bg-muted",
  )
  return (
    <>
      {left && (
        <button
          type="button"
          onClick={(e) => { e.stopPropagation(); onStep(-1) }}
          aria-label={formatMessage({ id: "composer.media.previous_image", defaultMessage: "Previous" })}
          className={cn(base, "left-2")}
        >
          <ChevronLeft className="size-4" aria-hidden />
        </button>
      )}
      {right && (
        <button
          type="button"
          onClick={(e) => { e.stopPropagation(); onStep(1) }}
          aria-label={formatMessage({ id: "composer.media.next_image", defaultMessage: "Next" })}
          className={cn(base, "right-2")}
        >
          <ChevronRight className="size-4" aria-hidden />
        </button>
      )}
    </>
  )
}

/**
 * Draws a `layoutMedia` result: one box at the item's shape,
 * a grid whose outer corners alone are rounded and whose last tile counts
 * the rest ("+N"), a sideways strip with the next item peeking in (no item wider than 85% of it), or one
 * frame that swipes with dots. What each tile holds is the caller's.
 */
export function PostMediaLayout({ layout, count, radius, gap, renderTile, keyOf = String, className, testId }: PostMediaLayoutProps) {
  const { formatMessage } = useIntl()
  const { scrollRef, handlers } = useDragScroll()
  const edges = useScrollEdges(scrollRef, count)
  const step = (dir: -1 | 1) => {
    const el = scrollRef.current
    if (!el) return
    const still = typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches
    el.scrollBy({ left: towardEnd(dir * (layout.mode === "frame" ? el.clientWidth : el.clientWidth * 0.8)), behavior: still ? "auto" : "smooth" })
  }

  if (layout.mode === "single") {
    return (
      <div
        data-testid={testId}
        data-layout="single"
        className={cn("relative max-w-full overflow-hidden", className)}
        style={{ ...boxStyle(layout), borderRadius: radius }}
      >
        <div className="absolute inset-0">{renderTile(0, { mode: "single", contain: layout.contain })}</div>
      </div>
    )
  }

  if (layout.mode === "grid") {
    const last = layout.tiles.length - 1
    return (
      <div
        data-testid={testId}
        data-layout="grid"
        className={cn("grid max-w-full overflow-hidden", className)}
        style={{
          aspectRatio: String(layout.ratio),
          width: boxWidth(layout.ratio, layout.maxHeight, layout.cap),
          gap,
          borderRadius: radius,
          gridTemplateColumns: layout.columns.map((c) => `minmax(0, ${c}fr)`).join(" "),
          gridTemplateRows: layout.rows.map((r) => `minmax(0, ${r}fr)`).join(" "),
        }}
      >
        {layout.tiles.map((t, at) => (
          <div
            key={keyOf(t.index)}
            className="relative min-h-0 min-w-0"
            style={{ gridColumn: `${t.col} / span ${t.colSpan}`, gridRow: `${t.row} / span ${t.rowSpan}` }}
          >
            <div className="absolute inset-0">{renderTile(t.index, { mode: "grid", contain: false })}</div>
            {layout.more > 0 && at === last && (
              <span
                data-testid="media-more"
                className="pointer-events-none absolute inset-0 grid place-items-center bg-black/55 text-2xl font-semibold text-white tabular-nums"
              >
                {formatMessage({ id: "composer.media.more", defaultMessage: "+{count}" }, { count: layout.more })}
              </span>
            )}
          </div>
        ))}
      </div>
    )
  }

  if (layout.mode === "strip") {
    // The editor's strip no taller than its cap (the pane's height on a short screen).
    const tall = (px: number) => (layout.cap ? `min(${px}px, ${layout.cap})` : `${px}px`)
    const vars = { "--strip-h": tall(layout.phoneHeight), "--strip-h-sm": tall(layout.height) } as CSSProperties
    return (
      <div data-testid={testId} data-layout="strip" className={cn("group/strip relative min-w-0", className)}>
        <div
          ref={scrollRef}
          onScroll={edges.read}
          {...handlers}
          className="flex snap-x snap-mandatory overflow-x-auto overflow-y-hidden overscroll-x-contain [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
          style={{ ...vars, gap }}
        >
          {layout.widths.map((w, index) => (
            <div
              key={keyOf(index)}
              className="relative h-(--strip-h) max-w-[85%] flex-none snap-start overflow-hidden sm:h-(--strip-h-sm)"
              style={{ aspectRatio: String(w), borderRadius: radius }}
            >
              {renderTile(index, { mode: "strip", contain: false })}
            </div>
          ))}
        </div>
        <ScrollArrows left={edges.left} right={edges.right} onStep={step} />
      </div>
    )
  }

  // One frame that swipes, with dots (Instagram's carousel, TikTok's photo set).
  return (
    <div
      data-testid={testId}
      data-layout="frame"
      className={cn("group/strip relative max-w-full overflow-hidden", className)}
      style={{ ...boxStyle(layout), borderRadius: radius }}
    >
      <div
        ref={scrollRef}
        onScroll={edges.read}
        {...handlers}
        className="flex size-full snap-x snap-mandatory overflow-x-auto overflow-y-hidden overscroll-x-contain [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
      >
        {Array.from({ length: count }, (_, index) => (
          <div key={keyOf(index)} className="relative size-full flex-none snap-center">
            {renderTile(index, { mode: "frame", contain: layout.contain })}
          </div>
        ))}
      </div>
      <ScrollArrows left={edges.left} right={edges.right} onStep={step} overlay />
      <span className="pointer-events-none absolute right-2 top-2 rounded-full bg-black/60 px-2 py-0.5 text-[11px] text-white tabular-nums">
        {Math.min(edges.index, count - 1) + 1}/{count}
      </span>
      <span data-testid="media-dots" aria-hidden className="pointer-events-none absolute inset-x-0 bottom-2 flex justify-center gap-1">
        {Array.from({ length: count }, (_, dot) => (
          <span key={dot} className={cn("size-1.5 rounded-full", dot === edges.index ? "bg-white" : "bg-white/50")} />
        ))}
      </span>
    </div>
  )
}
