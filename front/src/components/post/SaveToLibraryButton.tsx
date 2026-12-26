"use client"

import { useState } from "react"
import { BookmarkPlus, Loader2 } from "lucide-react"
import analytics from "@/lib/analytics"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import { apiErrorText } from "@/lib/apiErrorText"
import { isLimitError } from "@/services/api"
import { saveToLibrary } from "@/services/mediaLibrary"
import type { PostMedia } from "@/types/post"
import { Hint } from "@/components/ui/tooltip"

/**
 * "Save to library" on an attachment the library does not hold (a video: only
 * images are saved on their own). A full library answers 429
 * media_library_full, which the limit dialog already shows.
 */
/** `className` places it: the gallery gives it its zone in the tile's top row, left of remove. */
export function SaveToLibraryButton({ item, onSaved, className }: { item: PostMedia; onSaved: (assetId: string) => void; className?: string }) {
  const intl = useIntl()
  const [saving, setSaving] = useState(false)
  const label = intl.formatMessage({ id: "composer.media.save_to_library", defaultMessage: "Save to library" })

  const save = async () => {
    setSaving(true)
    try {
      const asset = await saveToLibrary(item.id)
      analytics.capture("library_save", { media_type: item.mediaType, duplicate: Boolean(asset.duplicate) })
      onSaved(asset.id)
      toast.success(intl.formatMessage({ id: "composer.media.saved_to_library", defaultMessage: "Saved to your library" }))
    } catch (err) {
      if (!isLimitError(err)) {
        toast.error(intl.formatMessage({ id: "composer.media.save_to_library_failed", defaultMessage: "Couldn't save to your library" }), {
          description: apiErrorText(err, intl),
        })
      }
    } finally {
      setSaving(false)
    }
  }

  return (
    <Hint content={label} wrapperClassName={className}>
      <button
        type="button"
        data-testid="media-save-to-library"
        onClick={(e) => {
          e.stopPropagation()
          void save()
        }}
        disabled={saving}
        aria-label={label}
        className="group/save flex size-full items-start justify-end pt-1 opacity-100 sm:pointer-fine:p-0 sm:opacity-0 transition-opacity sm:group-hover/media:opacity-100 focus-visible:opacity-100 [@media(hover:none)]:opacity-100 cursor-pointer disabled:cursor-wait"
      >
        <span className="flex size-9 shrink-0 sm:pointer-fine:size-6 @max-[10rem]:size-6 items-center justify-center bg-black/60 text-white group-hover/save:bg-black/80">
          {saving
            ? <Loader2 className="size-4 sm:pointer-fine:size-3.5 @max-[10rem]:size-3.5 animate-spin" />
            : <BookmarkPlus className="size-4 sm:pointer-fine:size-3.5 @max-[10rem]:size-3.5" />}
        </span>
      </button>
    </Hint>
  )
}
