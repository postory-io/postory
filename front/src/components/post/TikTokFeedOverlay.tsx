"use client"

import { createElement, type ReactNode } from "react"
import { Bookmark, Forward, Heart, MessageCircleMore, Music, Play, Plus, type LucideIcon } from "lucide-react"
import { cn } from "@/lib/utils"

/** One count of TikTok's rail: a filled glyph with a soft shadow, the number under it. */
function RailStat({ icon, value, on = false }: { icon: LucideIcon; value?: string; on?: boolean }) {
  return (
    <span className="flex flex-col items-center gap-0.5 text-[11.5px] font-semibold text-white [text-shadow:0_1px_2px_rgba(0,0,0,0.5)]">
      {createElement(icon, {
        "aria-hidden": true,
        strokeWidth: 1.25,
        className: cn("size-7 drop-shadow-[0_1px_2px_rgba(0,0,0,0.45)]", on ? "fill-[#fe2c55] text-[#fe2c55]" : "fill-white text-white"),
      })}
      {value && <span className="tabular-nums">{value}</span>}
    </span>
  )
}

interface TikTokFeedOverlayProps {
  /** The account's avatar at 42px (the rail) and 20px (the sound's disc). */
  avatar: (size: number) => ReactNode
  name: ReactNode
  /** After the name, dimmer: "· 2h". */
  meta?: ReactNode
  caption?: ReactNode
  sound: ReactNode
  /** Rail counts: likes, comments, saves, shares; none, the bare glyphs (a draft has none yet). */
  stats?: { likes?: string; replies?: string; saves?: string; shares?: string }
  /** No like / comment / save / share rail: the user's own post outside the composer's preview. */
  hideActions?: boolean
  /** A paused video: TikTok's big translucent ▶ in the middle. */
  paused?: boolean
  /** The follow + under the rail's avatar: someone else's video; off on the user's own post. */
  follow?: boolean
  /** The heart TikTok fills red once you like a video (the feed's examples). */
  liked?: boolean
  className?: string
}

/**
 * What TikTok's feed draws over a post's 9:16 frame: the bottom shade, the
 * right rail (avatar with its follow +, like, comment, save, share, the sound's
 * disc), the handle, caption and sound bottom-left. Pointer-transparent: the
 * frame under it keeps its own swipe and play.
 */
export function TikTokFeedOverlay({ avatar, name, meta, caption, sound, stats = {}, hideActions = false, paused, follow = true, liked = false, className }: TikTokFeedOverlayProps) {
  return (
    <div className={cn("pointer-events-none absolute inset-0", className)}>
      <div aria-hidden className="absolute inset-x-0 bottom-0 h-1/2 bg-gradient-to-t from-black/75 via-black/30 to-transparent" />
      {paused && (
        <span aria-hidden className="absolute inset-0 grid place-items-center">
          <Play className="size-14 fill-white/85 text-white/0 drop-shadow-[0_1px_6px_rgba(0,0,0,0.5)]" strokeWidth={0} />
        </span>
      )}
      <div aria-hidden className="absolute bottom-4 right-2.5 flex flex-col items-center gap-3.5">
        <span className="relative mb-2 flex rounded-full ring-2 ring-white">
          {avatar(42)}
          {follow && <span className="absolute -bottom-2 left-1/2 flex size-[18px] -translate-x-1/2 items-center justify-center rounded-full bg-[#fe2c55]">
            <Plus className="size-3 text-white" strokeWidth={3} />
          </span>}
        </span>
        {!hideActions && (
          <>
            <RailStat icon={Heart} value={stats.likes} on={liked} />
            <RailStat icon={MessageCircleMore} value={stats.replies} />
            <RailStat icon={Bookmark} value={stats.saves} />
            <RailStat icon={Forward} value={stats.shares} />
          </>
        )}
        <span className="mt-1 flex size-9 items-center justify-center rounded-full bg-[conic-gradient(#222,#555,#222,#555,#222)] motion-safe:animate-[spin_6s_linear_infinite]">
          {avatar(20)}
        </span>
      </div>
      <div className="absolute bottom-4 left-3.5 right-16 text-white [text-shadow:0_1px_2px_rgba(0,0,0,0.5)]">
        <p className="flex min-w-0 items-center gap-1.5 text-[14.5px] font-semibold">
          <span className="flex min-w-0 items-center gap-1 truncate">{name}</span>
          {meta && <span className="shrink-0 text-[12px] font-normal text-white/75">{meta}</span>}
        </p>
        {caption && <p className="mt-1 line-clamp-2 whitespace-pre-line break-words text-[13px] leading-[1.35]">{caption}</p>}
        <p className="mt-1.5 flex min-w-0 items-center gap-1.5 text-[12.5px]">
          <Music aria-hidden className="size-3.5 shrink-0" />
          <span className="truncate">{sound}</span>
        </p>
      </div>
    </div>
  )
}
