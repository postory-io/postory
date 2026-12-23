"use client"

import { useRef, useState } from "react"
import { Check, ImagePlus, Loader2, Upload } from "lucide-react"
import { useIntl } from "react-intl"

import { Hint } from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"

import type { BackdropChoice } from "./backdropChoice"

export interface BackdropTile extends BackdropChoice {
  name: string
}

const GRID = "grid grid-cols-4 gap-2 p-1 min-[480px]:grid-cols-[repeat(auto-fill,minmax(92px,1fr))]"

/** The ways to add one, a low row over the tiles: the backgrounds themselves take the room. */
const ADD = "flex min-h-10 flex-1 cursor-pointer items-center justify-center gap-2 rounded-lg border border-dashed border-line2 bg-card px-2 text-center text-[13px] leading-tight text-ink outline-none transition-colors hover:bg-panel focus-visible:ring-2 focus-visible:ring-ring max-md:min-h-11"

/** Backgrounds to choose one from: one Tab stop, arrows move, as in the Elements gallery. */
export function BackdropGrid({ tiles, chosen, onChoose, label, onUpload, uploading, onGenerate, generating }: {
  tiles: BackdropTile[]
  chosen: string | null
  onChoose: (choice: BackdropChoice) => void
  label: string
  /** Given: a button over the tiles that adds one more. */
  onUpload?: () => void
  uploading?: boolean
  /** Given: a button that has AI make one more; `generating`: its words are open. */
  onGenerate?: () => void
  generating?: boolean
}) {
  const intl = useIntl()
  const grid = useRef<HTMLDivElement>(null)
  const buttons = useRef<Array<HTMLButtonElement | null>>([])
  const [focused, setFocused] = useState<number | null>(null)
  const tabStop = Math.min(focused ?? Math.max(0, tiles.findIndex((tile) => tile.ref === chosen)), tiles.length - 1)

  const onKey = (event: React.KeyboardEvent, index: number) => {
    const columns = grid.current ? getComputedStyle(grid.current).gridTemplateColumns.split(" ").length : 1
    const line = grid.current && getComputedStyle(grid.current).direction === "rtl" ? -1 : 1
    const step: Record<string, number> = { ArrowRight: line, ArrowLeft: -line, ArrowDown: columns, ArrowUp: -columns }
    const next = event.key === "Home" ? 0 : event.key === "End" ? tiles.length - 1 : event.key in step ? index + step[event.key] : null
    if (next === null) return
    event.preventDefault()
    if (next < 0 || next >= tiles.length) return
    setFocused(next)
    buttons.current[next]?.focus()
  }

  return (
    <>
      {(onUpload || onGenerate) && (
        <div className="flex gap-2 p-1">
          {onUpload && (
            <button type="button" onClick={() => { if (!uploading) onUpload() }} aria-disabled={uploading} data-testid="backdrop-upload-tile"
              className={ADD}>
              {uploading ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <Upload className="size-4" aria-hidden />}
              {intl.formatMessage({ id: "backdrop.upload", defaultMessage: "Upload" })}
            </button>
          )}
          {onGenerate && (
            <button type="button" onClick={onGenerate} aria-expanded={generating} data-testid="backdrop-generate-tile" className={cn(ADD, generating && "bg-panel")}>
              <ImagePlus className="size-4" aria-hidden />
              {intl.formatMessage({ id: "backdrop.generate_with_ai", defaultMessage: "Generate with AI" })}
            </button>
          )}
        </div>
      )}
      {tiles.length > 0 && (
        <div ref={grid} role="group" aria-label={label} className={GRID} data-testid="backdrop-grid">
          {tiles.map(({ name, ...choice }, index) => {
            const on = choice.ref === chosen
            return (
              <Hint key={`${choice.ref}-${index}`} content={name} wrapperClassName="min-w-0">
                <button
                  ref={(node) => { buttons.current[index] = node }}
                  type="button"
                  aria-label={name}
                  aria-pressed={on}
                  tabIndex={index === tabStop ? 0 : -1}
                  onFocus={() => setFocused(index)}
                  onKeyDown={(event) => onKey(event, index)}
                  onClick={() => onChoose(choice)}
                  data-testid="backdrop-tile"
                  className={cn(
                    "relative block aspect-[4/3] w-full cursor-pointer overflow-hidden rounded-lg bg-panel outline-none ring-offset-2 ring-offset-card transition-shadow",
                    on ? "ring-2 ring-spot-text focus-visible:ring-4" : "hover:ring-2 hover:ring-line focus-visible:ring-2 focus-visible:ring-ring",
                  )}
                >
                  {/* eslint-disable-next-line @next/next/no-img-element -- a library file's own URL */}
                  <img src={choice.url} alt="" loading="lazy" draggable={false} className="size-full object-cover" />
                  {on && (
                    <span aria-hidden className="absolute end-1.5 top-1.5 grid size-5 place-items-center rounded-full bg-spot text-spot-ink">
                      <Check className="size-3.5" strokeWidth={2.5} />
                    </span>
                  )}
                </button>
              </Hint>
            )
          })}
        </div>
      )}
    </>
  )
}

export function BackdropGridLoading() {
  const intl = useIntl()
  return (
    <div role="status" className={GRID}>
      <span className="sr-only">{intl.formatMessage({ id: "common.loading", defaultMessage: "Loading..." })}</span>
      {[0, 1, 2, 3, 4, 5].map((n) => <div key={n} aria-hidden className="aspect-[4/3] w-full animate-pulse rounded-lg bg-muted" />)}
    </div>
  )
}
