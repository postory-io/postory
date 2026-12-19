"use client"

import { useIntl } from "react-intl"
import { AudioRow } from "@/components/media/audio"
import { cn } from "@/lib/utils"
import type { PostMedia } from "@/types/post"

/** What a row needs of an audio file. */
export type AudioAttachment = Pick<PostMedia, "publicUrl"> & Partial<Pick<PostMedia, "id" | "fileName" | "durationSeconds">>

/**
 * A post's audio files as a network's post plays them (Mastodon, Telegram): one
 * row each, its name, length and play. The previews draw it in place of a picture.
 */
export function AudioAttachmentRows({ items, className }: { items: readonly AudioAttachment[]; className?: string }) {
  const { formatMessage } = useIntl()
  if (items.length === 0) return null
  const fallback = formatMessage({ id: "composer.media.audio_alt", defaultMessage: "Attached audio" })
  return (
    <div className={cn("flex min-w-0 flex-col gap-2", className)} data-testid="post-audio">
      {items.map((item) => (
        <AudioRow key={item.id ?? item.publicUrl} src={item.publicUrl} name={item.fileName || fallback} durationSeconds={item.durationSeconds} />
      ))}
    </div>
  )
}
