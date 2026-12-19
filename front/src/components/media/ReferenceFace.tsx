"use client"

import { Film } from "lucide-react"

import { formatDuration } from "@/components/post/media/mediaLayout"

import type { AiVideoReference } from "./useAiVideoForm"

/** A reference video's face: the clip playing, or (a chat card's, its file unread) a film mark and its length. */
export function ReferenceFace({ reference, caption }: { reference: AiVideoReference; caption: string }) {
  return reference.url ? (
    <video src={reference.url} muted loop playsInline autoPlay className="size-full object-cover" aria-label={caption} />
  ) : (
    <span className="flex size-full flex-col items-center justify-center gap-1 text-dim" aria-label={caption}>
      <Film className="size-5" strokeWidth={1.75} aria-hidden />
      {reference.seconds != null && <span className="text-[10.5px] leading-none">{formatDuration(reference.seconds)}</span>}
    </span>
  )
}
