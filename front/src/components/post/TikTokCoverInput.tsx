"use client"

import { useRef, useState } from "react"
import { useIntl } from "react-intl"
import { cn } from "@/lib/utils"
import type { PostMedia } from "@/types/post"

interface TikTokCoverInputProps {
  media: PostMedia[]
  /** A photo post: the cover's place among the photos. A video: the frame, in milliseconds. */
  value: number
  onChange: (value: number) => void
  disabled?: boolean
}

/** The photo that stands for a TikTok photo post. */
function PhotoCover({ media, value, onChange, disabled }: TikTokCoverInputProps) {
  const intl = useIntl()
  return (
    <div role="radiogroup" aria-label={intl.formatMessage({ id: "tiktok.review.cover", defaultMessage: "Cover" })} className="flex flex-wrap gap-1.5">
      {media.map((item, index) => (
        <button
          key={item.id}
          type="button"
          role="radio"
          aria-checked={index === value}
          aria-label={intl.formatMessage({ id: "tiktok.review.cover_photo", defaultMessage: "Use photo {n} as cover" }, { n: index + 1 })}
          disabled={disabled}
          onClick={() => onChange(index)}
          className={cn(
            "size-12 overflow-hidden rounded-md border-2 bg-muted outline-none focus-visible:ring-[3px] focus-visible:ring-spot-text/30 disabled:opacity-60",
            index === value ? "border-spot-text" : "border-transparent",
          )}
        >
          {/* eslint-disable-next-line @next/next/no-img-element -- an attachment's own URL */}
          <img src={item.publicUrl} alt="" className="size-full object-cover" />
        </button>
      ))}
    </div>
  )
}

/** The video's frame shown as its cover (TikTok's, an Instagram reel's): a slider over the video. */
export function FrameCover({ item, value, onChange, disabled }: Omit<TikTokCoverInputProps, "media"> & { item: PostMedia }) {
  const intl = useIntl()
  const player = useRef<HTMLVideoElement>(null)
  const [read, setRead] = useState(0)
  const length = item.durationSeconds ?? read
  const seconds = Math.min(value / 1000, length || value / 1000)
  const label = intl.formatMessage({ id: "tiktok.review.frame", defaultMessage: "Cover frame (seconds)" })
  return (
    <div className="flex w-full min-w-0 items-center gap-3">
      <video
        ref={player}
        src={item.publicUrl}
        muted
        playsInline
        preload="metadata"
        aria-hidden="true"
        onLoadedMetadata={(event) => {
          if (Number.isFinite(event.currentTarget.duration)) setRead(event.currentTarget.duration)
          event.currentTarget.currentTime = value / 1000
        }}
        className="aspect-[9/16] w-12 shrink-0 rounded-md bg-black object-cover"
      />
      <input
        type="range"
        min={0}
        max={length || 1}
        step={0.1}
        value={seconds}
        disabled={disabled || !length}
        aria-label={label}
        onChange={(event) => {
          const next = Number(event.target.value)
          if (player.current) player.current.currentTime = next
          onChange(Math.round(next * 1000))
        }}
        className="h-9 min-w-0 flex-1 accent-spot-text"
      />
      <span className="shrink-0 text-xs tabular-nums text-muted-foreground">
        {seconds.toFixed(1)} {intl.formatMessage({ id: "tiktok.review.frame_of", defaultMessage: "of {length} s" }, { length: Math.floor(length * 10) / 10 })}
      </span>
    </div>
  )
}

/** A TikTok post's cover: one of its photos, or a frame of its video. */
export function TikTokCoverInput({ media, ...input }: TikTokCoverInputProps) {
  const first = media[0]
  if (!first) return null
  return first.mediaType === "video" ? <FrameCover key={first.id} item={first} {...input} /> : <PhotoCover media={media} {...input} />
}
