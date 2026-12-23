"use client"

import { useLayoutEffect, useRef, useState } from "react"
import { Loader2 } from "lucide-react"
import { useIntl } from "react-intl"

import { backdropLayout, SHADOW_RGB, type BackdropSettings } from "@/lib/backdropGeometry"

import type { BackdropChoice } from "./backdropChoice"

type Size = [width: number, height: number]

interface Picture {
  url: string
  width?: number | null
  height?: number | null
}

const knownSize = ({ width, height }: Picture): Size | null => (width && height ? [width, height] : null)

/** Before the box is measured (and where nothing measures it). */
const FIRST_BOX: Size = [480, 360]

/**
 * The file as the server will draw it, scaled to the room there is: `backdropLayout` places everything, so nothing
 * here decides a size of its own.
 */
export function BackdropPreview({ picture, bare, background, settings, hint, onSize, onBackgroundError }: {
  picture: Picture
  /** Still reading what the picture was made from: the picture alone, with nothing under it. */
  bare: boolean
  background: BackdropChoice | null
  settings: BackdropSettings
  /** A quiet line under the picture (no background yet). */
  hint?: string
  /** The background's own size, once its file is read (the "Background" shape). */
  onSize: (ref: string, size: Size) => void
  onBackgroundError: () => void
}) {
  const intl = useIntl()
  const box = useRef<HTMLDivElement>(null)
  const [room, setRoom] = useState<Size>(FIRST_BOX)
  // What the browser read, by address: it knows a turned photo's real shape.
  const [read, setRead] = useState<{ url: string; size: Size } | null>(null)

  useLayoutEffect(() => {
    const node = box.current
    if (!node) return
    // clientWidth: the window's opening zoom does not change it.
    const measure = () => { if (node.clientWidth && node.clientHeight) setRoom([node.clientWidth, node.clientHeight]) }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(node)
    return () => observer.disconnect()
  }, [])

  const photo = (read?.url === picture.url ? read.size : null) ?? knownSize(picture)
  const under = (background && knownSize(background)) ?? photo
  const layout = photo && under && !bare ? backdropLayout(photo, under, settings) : null
  const scale = layout ? Math.min(room[0] / layout.width, room[1] / layout.height) : 1

  const image = (style: React.CSSProperties | undefined, className?: string) => (
    // eslint-disable-next-line @next/next/no-img-element -- a user's file at its own URL
    <img key={picture.url} src={picture.url} alt="" draggable={false} style={style} className={className} data-testid="backdrop-preview-photo"
      onLoad={(event) => {
        const { naturalWidth, naturalHeight } = event.currentTarget
        if (naturalWidth && naturalHeight) setRead({ url: picture.url, size: [naturalWidth, naturalHeight] })
      }} />
  )

  return (
    <div className="flex h-full min-h-0 flex-col items-center rounded-2xl bg-panel p-4 md:p-5" data-testid="backdrop-preview">
      <div ref={box} className="flex min-h-0 w-full flex-1 items-center justify-center" role="img"
        aria-label={intl.formatMessage({ id: "backdrop.preview", defaultMessage: "Preview" })}>
        {layout ? (
          <div dir="ltr" className="relative shrink-0 overflow-hidden bg-foreground/[0.08]" data-testid="backdrop-canvas"
            style={{ width: layout.width * scale, height: layout.height * scale }}>
            {background && (
              // eslint-disable-next-line @next/next/no-img-element -- a user's file at its own URL
              <img key={background.url} src={background.url} alt="" draggable={false} onError={onBackgroundError}
                onLoad={(event) => {
                  const { naturalWidth, naturalHeight } = event.currentTarget
                  if (naturalWidth && naturalHeight) onSize(background.ref, [naturalWidth, naturalHeight])
                }}
                className="absolute inset-0 size-full object-cover" data-testid="backdrop-preview-background" />
            )}
            <div className="absolute" style={{
              left: layout.x * scale,
              top: layout.y * scale,
              width: layout.photoWidth * scale,
              height: layout.photoHeight * scale,
              // A filter, not a box shadow: a transparent picture casts its own shape, as in the file.
              filter: layout.shadowAlpha
                ? `drop-shadow(0 ${layout.shadowDrop * scale}px ${layout.shadowBlur * scale}px rgb(${SHADOW_RGB} / ${layout.shadowAlpha}))`
                : undefined,
            }}>
              {image({ borderRadius: layout.radius * scale }, "size-full")}
            </div>
          </div>
        ) : image(undefined, "max-h-full max-w-full object-contain")}
      </div>
      {bare ? (
        <p role="status" className="flex h-9 shrink-0 items-end gap-2 text-sm text-dim">
          <Loader2 className="size-4 animate-spin" aria-hidden />
          {intl.formatMessage({ id: "common.loading", defaultMessage: "Loading..." })}
        </p>
      ) : hint && <p className="shrink-0 pt-4 text-center text-sm text-pretty text-dim" data-testid="backdrop-hint">{hint}</p>}
    </div>
  )
}
