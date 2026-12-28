"use client"

import { Film, Play } from "lucide-react"

import { formatDuration } from "@/components/post/media/mediaLayout"

import type { AiVideoReference } from "./useAiVideoForm"

/** A reference video's face: the clip playing (`still`: its first frame and length), or, its file gone, a film mark. */
export function ReferenceFace({ reference, caption, still = false }: { reference: AiVideoReference; caption: string; still?: boolean }) {
  return reference.url && still ? (
    <>
      <video src={`${reference.url}#t=0.1`} muted playsInline preload="metadata" className="size-full bg-black object-cover" aria-label={caption} />
      <span className="pointer-events-none absolute inset-0 grid place-items-center" aria-hidden>
        <span className="grid size-6 place-items-center rounded-full bg-black/60 text-white"><Play className="size-3 fill-current" /></span>
      </span>
      {reference.seconds != null && (
        <span className="pointer-events-none absolute bottom-1 right-1 rounded-[4px] bg-black/60 px-1 text-[10px] leading-4 text-white">{formatDuration(reference.seconds)}</span>
      )}
    </>
  ) : reference.url ? (
    <video src={reference.url} muted loop playsInline autoPlay className="size-full object-cover" aria-label={caption} />
  ) : (
    <span className="flex size-full flex-col items-center justify-center gap-1 text-dim" aria-label={caption}>
      <Film className="size-5" strokeWidth={1.75} aria-hidden />
      {reference.seconds != null && <span className="text-[10.5px] leading-none">{formatDuration(reference.seconds)}</span>}
    </span>
  )
}
