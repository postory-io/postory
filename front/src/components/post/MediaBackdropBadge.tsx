"use client"

import { Frame } from "lucide-react"
import { useIntl } from "react-intl"

import { useBackdropWindow } from "@/components/media/backdrop/useBackdropWindow"
import { Hint } from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"
import type { BackdropResult } from "@/services/backdrops"
import type { PostMedia } from "@/types/post"

/** The attachment showing another library image, until the save puts it there (`PostMedia.stagedAssetId`). */
export function stagedPicture(item: PostMedia, image: BackdropResult): PostMedia {
  return {
    ...item,
    publicUrl: image.url,
    mimeType: image.mime_type,
    fileSize: image.file_size,
    fileName: image.file_name,
    width: image.width ?? undefined,
    height: image.height ?? undefined,
    assetId: image.id,
    stagedAssetId: image.id,
  }
}

/**
 * "Put on a background" on an attached image, in the tile's other corner from ALT. The tile shows the result at
 * once; the post takes it with the next save, the attachment staying the same one.
 */
export function MediaBackdropBadge({ item, onChanged }: { item: PostMedia; onChanged: (item: PostMedia) => void }) {
  const intl = useIntl()
  const backdrop = useBackdropWindow("composer", (result) => onChanged(stagedPicture(item, result)))
  const label = intl.formatMessage({ id: "backdrop.action", defaultMessage: "Put on a background" })
  return (
    <>
      <Hint content={label}>
        <button
          type="button"
          data-testid="media-backdrop-badge"
          aria-label={label}
          onClick={(event) => {
            event.stopPropagation()
            backdrop.start({ imageId: item.stagedAssetId ?? item.id, url: item.publicUrl, width: item.width, height: item.height })
          }}
          onPointerDown={(event) => event.stopPropagation()}
          // The ALT badge's sizes, mirrored: a 44px touch target on a touch screen around the same small chip.
          className={cn(
            "group/backdrop absolute right-0 bottom-0 flex h-[min(2.75rem,calc(100%-2.75rem))] w-[min(2.75rem,calc(100%-2.75rem))] cursor-pointer items-end justify-end p-1 text-white/90",
            "sm:pointer-fine:right-1 sm:pointer-fine:bottom-1 sm:pointer-fine:size-6 sm:pointer-fine:items-center sm:pointer-fine:justify-center sm:pointer-fine:bg-black/50 sm:pointer-fine:p-0 sm:pointer-fine:hover:bg-black/70",
          )}
        >
          <span className="inline-flex size-6 shrink-0 items-center justify-center bg-black/50 group-hover/backdrop:bg-black/70 sm:pointer-fine:contents">
            <Frame className="size-3.5" aria-hidden />
          </span>
        </button>
      </Hint>
      {backdrop.dialog}
    </>
  )
}
